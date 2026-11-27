# Copied verbatim from the Bubble Local RAG (D:/dev/build-localrag-60fee52/src/local_rag/core/improved_chunker.py, 2026-11-11).
# Do not edit here without porting the change back.
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
import logging

logger = logging.getLogger(__name__)


class ContextualPrefixGenerator:
    """Generates situating context prefixes for chunks (Anthropic Contextual Retrieval, 2024).

    Two modes:
      - "metadata" (default): builds a prefix from existing chunk metadata (free, fast).
      - "llm": calls a lightweight LLM to generate a 1-2 sentence summary that
        situates the chunk within the broader document (higher quality, costs API calls).
    """

    def __init__(
        self,
        mode: str = "metadata",
        llm_callable: Optional[Callable[[str, str], str]] = None,
    ):
        """
        Args:
            mode: "metadata" or "llm"
            llm_callable: async-compatible function(document_summary, chunk_text) -> prefix.
                          Required when mode="llm".
        """
        if mode not in ("metadata", "llm"):
            raise ValueError(f"Unknown contextual prefix mode: {mode!r}")
        self.mode = mode
        self._llm_callable = llm_callable

    # ------------------------------------------------------------------
    # metadata mode
    # ------------------------------------------------------------------
    def _build_metadata_prefix(self, chunk: Dict[str, Any], filename: str) -> str:
        parts: List[str] = []

        # Document identity
        clean_name = re.sub(r"\.[^.]+$", "", filename).replace("_", " ").replace("-", " ")
        parts.append(f"From document \"{clean_name}\"")

        # Section hierarchy
        section_path = chunk.get("section_path", "")
        if section_path:
            parts.append(f"section: {section_path}")

        # Page location
        pages = chunk.get("page_numbers", [])
        if pages:
            page_str = ", ".join(str(p) for p in pages[:3])
            parts.append(f"page{'s' if len(pages) > 1 else ''} {page_str}")

        # Content-type hints
        hints: List[str] = []
        if chunk.get("has_table"):
            hints.append("tabular data")
        if chunk.get("has_image"):
            hints.append("image description")
        if chunk.get("has_formula"):
            hints.append("mathematical formula")
        if chunk.get("has_list"):
            hints.append("list items")
        if hints:
            parts.append(f"containing {', '.join(hints)}")

        return ". ".join(parts) + "."

    # ------------------------------------------------------------------
    # LLM mode
    # ------------------------------------------------------------------

    # Prompt kept short to minimise cost (gpt-4o-mini ~$0.00003/call).
    _LLM_PROMPT_TEMPLATE = (
        "You are helping improve search retrieval for a RAG system.\n"
        "Given the document title and a chunk of text, write a SHORT (1-2 sentence) "
        "context that situates this chunk within the broader document. "
        "Focus on WHAT the chunk discusses and WHERE it fits in the document structure.\n"
        "Do NOT repeat the chunk content. Do NOT add opinions.\n\n"
        "Document: {filename}\n\n"
        "Chunk text:\n{chunk_text}\n\n"
        "Context:"
    )

    def _build_llm_prefix(self, chunk: Dict[str, Any], filename: str) -> str:
        if self._llm_callable is None:
            logger.warning("LLM callable not set, falling back to metadata prefix")
            return self._build_metadata_prefix(chunk, filename)

        chunk_text = str(chunk.get("text", ""))[:1500]  # cap to control cost
        prompt = self._LLM_PROMPT_TEMPLATE.format(
            filename=filename,
            chunk_text=chunk_text,
        )
        try:
            prefix = self._llm_callable(filename, prompt)
            return prefix.strip()
        except Exception as exc:
            logger.warning(f"LLM prefix generation failed, falling back to metadata: {exc}")
            return self._build_metadata_prefix(chunk, filename)

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def generate(self, chunk: Dict[str, Any], filename: str) -> str:
        if self.mode == "llm":
            return self._build_llm_prefix(chunk, filename)
        return self._build_metadata_prefix(chunk, filename)


class ImprovedChunker:
    """
    Improved chunking strategy that respects document structure and element types.
    Supports optional Contextual Chunking (Anthropic 2024) via ContextualPrefixGenerator.
    """

    def __init__(self,
                 max_tokens: int = 800,
                 min_tokens: int = 200,
                 overlap_tokens: int = 100,
                 contextual_prefix_generator: Optional[ContextualPrefixGenerator] = None):
        """
        Args:
            max_tokens: Maximum tokens per chunk (approximately 4 chars per token)
            min_tokens: Minimum tokens to consider merging with next element
            overlap_tokens: Overlap size for context continuity
            contextual_prefix_generator: Optional generator for contextual prefixes
        """
        self.max_chars = max_tokens * 4  # Rough approximation
        self.min_chars = min_tokens * 4
        self.overlap_chars = overlap_tokens * 4
        self._markdown_heading_re = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$")
        self._section_number_re = re.compile(r"^\s*((?:\d+\.)*\d+)\s*(.+)?$")
        # Detects numbered headings the extractor missed (e.g. "2.1 Funktionale Anforderungen").
        # Matches lines that START with a section number and are short enough to be a heading.
        # Multi-level: "2.1 Something", "3.4.2 Title"
        self._numbered_heading_re = re.compile(
            r"^\s*(\d{1,3}(?:\.\d{1,3})+)\s+([A-ZÄÖÜa-zäöüß][\w\s\-/,()äöüÄÖÜß]{2,120})\s*$"
        )
        # Single-level: "4. Leistungspakete", "1. Introduction" (requires uppercase after dot-space)
        self._single_level_heading_re = re.compile(
            r"^\s*(\d{1,3})\.\s+([A-ZÄÖÜa-zäöüß][\w\s\-/,()äöüÄÖÜß]{2,120})\s*$"
        )
        self._ctx_prefix_gen = contextual_prefix_generator

    def _looks_like_heading(self, element: Dict, running_headers: Optional[set] = None) -> bool:
        """Detect headings the PDF extractor missed.

        Returns True if the element text looks like a numbered section heading
        (e.g. '2.1 Funktionale Anforderungen') even though the extractor
        classified it as NarrativeText or similar.

        If *running_headers* is provided, text that appears in that set is
        treated as a repeated page header/footer and NOT a section break.
        """
        text = element.get("text", "").strip()
        element_type = element.get("type", "")

        # Skip running page headers/footers (same Title text appearing on every page)
        if running_headers and text in running_headers:
            return False

        if element_type in ("Title", "Header"):
            return True  # already known heading
        if not text or len(text) > 150:
            return False  # too long to be a heading
        # Match numbered sections: "2.1 Something", "3.4.2 Title text"
        if self._numbered_heading_re.match(text):
            return True
        # Match single-level numbered sections: "4. Leistungspakete"
        if self._single_level_heading_re.match(text):
            return True
        # Match markdown headings in raw text: "## Something"
        if self._markdown_heading_re.match(text):
            return True
        return False

    @staticmethod
    def _detect_running_headers(elements: List[Dict], threshold: int = 3) -> set:
        """Identify running page headers/footers.

        If the same Title/Header text appears *threshold* or more times across
        elements, it is almost certainly a repeated page header or footer
        (e.g. 'Anlage 1 – Leistungsbeschreibung ...').  These should NOT
        trigger section breaks.
        """
        from collections import Counter
        title_counts: Counter = Counter()
        for el in elements:
            if el.get("type") in ("Title", "Header"):
                text = el.get("text", "").strip()
                if text:
                    title_counts[text] += 1
        return {text for text, count in title_counts.items() if count >= threshold}

    def chunk_document(self, elements: List[Dict], filename: str) -> List[Dict]:
        """
        Main chunking method that processes all elements

        Returns list of chunks with metadata
        """
        # Pre-scan: detect repeated page headers/footers so we don't split on them
        self._running_headers = self._detect_running_headers(elements)
        if self._running_headers:
            logger.info(f"Detected {len(self._running_headers)} running header(s), will skip as section breaks")

        chunks = []
        current_section = {"header": "", "elements": []}

        for element in elements:
            element_type = element.get('type', 'Text')
            text = element.get('text', '').strip()

            if not text:
                continue

            # Detect section breaks: explicit Title/Header types OR
            # numbered headings the extractor missed (e.g. "2.1 Something")
            # Running page headers are excluded from triggering breaks.
            if self._looks_like_heading(element, running_headers=self._running_headers):
                # Process accumulated section before starting new one
                if current_section['elements']:
                    section_chunks = self._process_section(
                        current_section['elements'],
                        current_section['header'],
                        filename
                    )
                    chunks.extend(section_chunks)

                # Start new section
                current_section = {
                    "header": text,
                    "elements": [element]
                }
            else:
                current_section['elements'].append(element)
        
        # Process final section
        if current_section['elements']:
            section_chunks = self._process_section(
                current_section['elements'],
                current_section['header'],
                filename
            )
            chunks.extend(section_chunks)

        chunks = self._merge_heading_only_chunks(chunks)
        chunks = self._propagate_section_context(chunks)

        # Contextual Chunking: prepend situating context to each chunk
        if self._ctx_prefix_gen is not None:
            chunks = self._apply_contextual_prefixes(chunks, filename)

        # Add chunk indices
        for i, chunk in enumerate(chunks):
            chunk['chunk_index'] = i

        return chunks
    
    def _process_section(self, elements: List[Dict], section_header: str, 
                        filename: str) -> List[Dict]:
        """Process a section into appropriately sized chunks"""
        
        # Calculate total section size
        total_size = sum(len(e.get('text', '')) for e in elements)
        
        # Strategy 1: Small sections stay together
        if total_size <= self.max_chars:
            return [self._create_single_chunk(elements, section_header, filename)]
        
        # Strategy 2: Process element by element with intelligent merging
        return self._chunk_by_elements(elements, section_header, filename)
    
    def _chunk_by_elements(self, elements: List[Dict], section_header: str,
                          filename: str) -> List[Dict]:
        """Chunk elements intelligently based on type and size"""
        chunks = []
        current_batch = []
        current_size = 0
        
        # Add section header context to first chunk
        header_context = f"## {section_header}\n\n" if section_header else ""
        
        for element in elements:
            element_type = element.get('type', 'Text')
            text = element.get('text', '').strip()
            
            if not text:
                continue
            
            element_size = len(text)
            
            # Handle heading elements (explicit type OR regex-detected)
            if self._looks_like_heading(element, running_headers=getattr(self, '_running_headers', None)):
                # Keep headings with the next content chunk (avoid heading-only chunks)
                if current_batch and current_size > self.min_chars:
                    chunks.append(self._create_chunk_from_batch(
                        current_batch, section_header, filename, header_context
                    ))
                    header_context = ""
                    current_batch = []
                    current_size = 0
                heading_markdown = f"### {text}"
                if heading_markdown.lower() not in header_context.lower():
                    if header_context.strip():
                        header_context = f"{header_context.rstrip()}\n{heading_markdown}\n\n"
                    else:
                        header_context = f"{heading_markdown}\n\n"
                continue
                
            elif element_type == 'Image':
                # Images (descriptions): Keep with context, mark specially
                if current_size + element_size + len(header_context) > self.max_chars:
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    current_batch = [element]
                    current_size = element_size
                else:
                    current_batch.append(element)
                    current_size += element_size
                    
            elif element_type == 'Table':
                # Tables: Try to keep intact, but split if too large
                if element_size > self.max_chars:
                    # Save current batch first
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        current_batch = []
                        current_size = 0
                        header_context = ""
                    
                    # Split large table
                    table_chunks = self._split_large_table(
                        element,
                        section_header,
                        filename,
                        header_context=header_context,
                    )
                    chunks.extend(table_chunks)
                    header_context = ""
                    
                elif current_size + element_size + len(header_context) > self.max_chars:
                    # Save current batch and start new with table
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    
                    current_batch = [element]
                    current_size = element_size
                else:
                    # Add to current batch
                    current_batch.append(element)
                    current_size += element_size
                    
            elif element_type == 'NarrativeText':
                # Narrative text: Can be split at sentence level if needed
                if element_size > self.max_chars:
                    # Save current batch first
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        current_batch = []
                        current_size = 0
                        header_context = ""
                    
                    # Split narrative at sentences
                    narrative_chunks = self._split_narrative(
                        element,
                        section_header,
                        filename,
                        header_context=header_context,
                    )
                    chunks.extend(narrative_chunks)
                    header_context = ""
                    
                elif current_size + element_size + len(header_context) > self.max_chars:
                    # Save batch and start new
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    
                    current_batch = [element]
                    current_size = element_size
                else:
                    # Add to batch
                    current_batch.append(element)
                    current_size += element_size
            
            elif element_type in ['ListItem', 'BulletedText', 'List']:
                # Lists: Keep together when possible
                if current_size + element_size + len(header_context) > self.max_chars:
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    current_batch = [element]
                    current_size = element_size
                else:
                    current_batch.append(element)
                    current_size += element_size
            
            elif element_type in ['Formula', 'FigureCaption', 'Caption']:
                # Formulas/Captions: Keep with surrounding content
                if current_size + element_size + len(header_context) > self.max_chars:
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    current_batch = [element]
                    current_size = element_size
                else:
                    current_batch.append(element)
                    current_size += element_size
            
            elif element_type in ['PageBreak', 'Footer', 'Header']:
                # Structural elements: Usually skip or minimal handling
                continue
            
            elif element_type in ['Address', 'EmailAddress', 'Link', 'PageNumber']:
                # Metadata elements: Include if not too small
                if element_size > 20:  # Skip very short metadata
                    if current_size + element_size + len(header_context) > self.max_chars:
                        if current_batch:
                            chunks.append(self._create_chunk_from_batch(
                                current_batch, section_header, filename, header_context
                            ))
                            header_context = ""
                        current_batch = [element]
                        current_size = element_size
                    else:
                        current_batch.append(element)
                        current_size += element_size
            
            elif element_type in ['UncategorizedText', 'Text']:
                # Generic text: Merge small ones, respect boundaries
                if current_size + element_size + len(header_context) > self.max_chars:
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    
                    current_batch = [element]
                    current_size = element_size
                else:
                    current_batch.append(element)
                    current_size += element_size
            
            else:
                # Unknown element types: Treat as regular text
                if current_size + element_size + len(header_context) > self.max_chars:
                    if current_batch:
                        chunks.append(self._create_chunk_from_batch(
                            current_batch, section_header, filename, header_context
                        ))
                        header_context = ""
                    current_batch = [element]
                    current_size = element_size
                else:
                    current_batch.append(element)
                    current_size += element_size
        
        # Add final batch
        if current_batch:
            chunks.append(self._create_chunk_from_batch(
                current_batch, section_header, filename, header_context
            ))
        
        return chunks
    
    def _split_large_table(
        self,
        table_element: Dict,
        section_header: str,
        filename: str,
        header_context: str = "",
    ) -> List[Dict]:
        """Split a large table into multiple chunks by rows"""
        text = table_element['text']
        chunks = []
        
        # Try to split by rows (looking for newlines or common delimiters)
        rows = text.split('\n')
        
        current_rows = []
        current_size = 0
        
        table_prefix = (header_context or "").strip()
        if not table_prefix and section_header:
            table_prefix = f"## {section_header}"
        if table_prefix:
            table_prefix = f"{table_prefix.rstrip()}\n"
        
        for row in rows:
            row_size = len(row)

            if row_size > self.max_chars:
                if current_rows:
                    chunk_text = f"{table_prefix}[TABLE - Part {len(chunks) + 1}]\n" + '\n'.join(current_rows)
                    chunks.append(self._create_chunk(
                        chunk_text, [table_element], section_header, filename,
                        has_table=True, is_partial=True
                    ))
                    current_rows = []
                    current_size = 0

                split_parts = self._split_text_hard(row, self.max_chars - len(table_prefix) - 40)
                split_group_id = f"table-row-{len(chunks) + 1}"
                split_count = len(split_parts)
                for part_index, part in enumerate(split_parts, start=1):
                    chunk_text = f"{table_prefix}[TABLE - Part {len(chunks) + 1}]\n{part}"
                    chunk = self._create_chunk(
                        chunk_text, [table_element], section_header, filename,
                        has_table=True, is_partial=True
                    )
                    chunk.update({
                        "split_group_id": split_group_id,
                        "split_part_index": part_index,
                        "split_part_count": split_count,
                        "split_reason": "oversized_table_row",
                        "has_previous_part": part_index > 1,
                        "has_next_part": part_index < split_count,
                    })
                    chunks.append(chunk)
                continue
            
            if current_size + row_size > self.max_chars and current_rows:
                # Save current chunk
                chunk_text = f"{table_prefix}[TABLE - Part {len(chunks) + 1}]\n" + '\n'.join(current_rows)
                chunks.append(self._create_chunk(
                    chunk_text, [table_element], section_header, filename, 
                    has_table=True, is_partial=True
                ))
                current_rows = [row]
                current_size = row_size
            else:
                current_rows.append(row)
                current_size += row_size
        
        # Add final rows
        if current_rows:
            chunk_text = f"{table_prefix}[TABLE - Part {len(chunks) + 1}]\n" + '\n'.join(current_rows)
            chunks.append(self._create_chunk(
                chunk_text, [table_element], section_header, filename,
                has_table=True, is_partial=True
            ))
        
        return chunks

    @staticmethod
    def _split_text_hard(text: str, max_chars: int) -> List[str]:
        """Split text even when it has no useful sentence or row boundaries."""
        max_chars = max(500, int(max_chars or 0))
        value = str(text or "").strip()
        if not value:
            return []
        if len(value) <= max_chars:
            return [value]

        parts: List[str] = []
        start = 0
        while start < len(value):
            end = min(len(value), start + max_chars)
            if end < len(value):
                window_start = max(start, end - 250)
                break_at = max(
                    value.rfind("\n", window_start, end),
                    value.rfind(" ", window_start, end),
                    value.rfind(",", window_start, end),
                    value.rfind(";", window_start, end),
                    value.rfind("|", window_start, end),
                )
                if break_at > start:
                    end = break_at + 1
            part = value[start:end].strip()
            if part:
                parts.append(part)
            start = end
        return parts
    
    def _split_narrative(
        self,
        narrative_element: Dict,
        section_header: str,
        filename: str,
        header_context: str = "",
    ) -> List[Dict]:
        """Split long narrative text at sentence boundaries"""
        text = narrative_element['text']
        chunks = []
        
        # Split into sentences (simple approach)
        import re
        sentences = re.split(r'(?<=[.!?])\s+', text)
        
        current_sentences = []
        current_size = 0
        
        narrative_header_context = header_context or (f"## {section_header}\n\n" if section_header else "")
        overlap_sentences = []
        
        for sentence in sentences:
            sentence_size = len(sentence)

            if sentence_size > self.max_chars:
                if current_sentences:
                    chunk_text = narrative_header_context + ' '.join(overlap_sentences + current_sentences)
                    while len(chunk_text) > self.max_chars and len(overlap_sentences) > 1:
                        overlap_sentences = overlap_sentences[1:]
                        chunk_text = narrative_header_context + ' '.join(overlap_sentences + current_sentences)
                    chunks.append(self._create_chunk(
                        chunk_text, [narrative_element], section_header, filename
                    ))
                    overlap_sentences = current_sentences[-2:] if len(current_sentences) >= 2 else current_sentences[-1:]
                    current_sentences = []
                    current_size = sum(len(s) for s in overlap_sentences)

                hard_limit = self.max_chars - len(narrative_header_context)
                split_parts = self._split_text_hard(sentence, hard_limit)
                split_group_id = f"narrative-{len(chunks) + 1}"
                split_count = len(split_parts)
                for part_index, part in enumerate(split_parts, start=1):
                    chunk_text = narrative_header_context + part
                    chunk = self._create_chunk(
                        chunk_text, [narrative_element], section_header, filename,
                        is_partial=True
                    )
                    chunk.update({
                        "split_group_id": split_group_id,
                        "split_part_index": part_index,
                        "split_part_count": split_count,
                        "split_reason": "oversized_narrative_boundary",
                        "has_previous_part": part_index > 1,
                        "has_next_part": part_index < split_count,
                    })
                    chunks.append(chunk)
                    narrative_header_context = ""
                overlap_sentences = []
                current_size = 0
                continue
            
            if current_size + sentence_size > self.max_chars and current_sentences:
                # Create chunk with overlap from previous
                chunk_text = narrative_header_context + ' '.join(overlap_sentences + current_sentences)
                while len(chunk_text) > self.max_chars and len(overlap_sentences) > 1:
                    overlap_sentences = overlap_sentences[1:]
                    chunk_text = narrative_header_context + ' '.join(overlap_sentences + current_sentences)
                chunks.append(self._create_chunk(
                    chunk_text, [narrative_element], section_header, filename
                ))
                
                # Prepare overlap for next chunk (last 1-2 sentences)
                overlap_sentences = current_sentences[-2:] if len(current_sentences) >= 2 else current_sentences[-1:]
                current_sentences = [sentence]
                current_size = sentence_size + sum(len(s) for s in overlap_sentences)
                narrative_header_context = ""  # Only first chunk gets header
            else:
                current_sentences.append(sentence)
                current_size += sentence_size
        
        # Add final chunk
        if current_sentences:
            tail_overlap = list(overlap_sentences)
            chunk_text = narrative_header_context + ' '.join(tail_overlap + current_sentences)
            while len(chunk_text) > self.max_chars and len(tail_overlap) > 1:
                tail_overlap = tail_overlap[1:]
                chunk_text = narrative_header_context + ' '.join(tail_overlap + current_sentences)
            chunks.append(self._create_chunk(
                chunk_text, [narrative_element], section_header, filename
            ))
        
        return chunks
    
    def _create_single_chunk(self, elements: List[Dict], section_header: str,
                           filename: str) -> Dict:
        """Create a single chunk from all elements in a small section"""
        text_parts = []
        
        if section_header:
            text_parts.append(f"## {section_header}\n")
        
        for element in elements:
            element_type = element.get('type', 'Text')
            text = element.get('text', '').strip()
            
            if element_type == 'Table':
                text_parts.append(f"\n[TABLE]\n{text}\n[END TABLE]\n")
            elif element_type in ['Title', 'Header']:
                continue  # Already added as section header
            else:
                text_parts.append(text)
        
        chunk_text = '\n'.join(text_parts)
        return self._create_chunk(chunk_text, elements, section_header, filename)
    
    def _create_chunk_from_batch(self, elements: List[Dict], section_header: str,
                                filename: str, header_context: str = "") -> Dict:
        """Create chunk from a batch of elements"""
        text_parts = [header_context] if header_context else []
        
        for element in elements:
            element_type = element.get('type', 'Text')
            text = element.get('text', '').strip()
            
            if element_type == 'Table':
                text_parts.append(f"\n[TABLE]\n{text}\n[END TABLE]\n")
            elif element_type == 'Image':
                text_parts.append(f"\n[IMAGE DESCRIPTION: {text}]\n")
            elif element_type in ['Title', 'Header']:
                continue
            elif element_type in ['ListItem', 'BulletedText']:
                text_parts.append(f"- {text}\n")
            elif element_type == 'Formula':
                text_parts.append(f"\n[FORMULA: {text}]\n")
            elif element_type in ['FigureCaption', 'Caption']:
                text_parts.append(f"\n[CAPTION: {text}]\n")
            elif element_type == 'NarrativeText':
                text_parts.append(f"{text}\n")
            else:
                text_parts.append(text)
        
        chunk_text = '\n'.join(text_parts)
        return self._create_chunk(chunk_text, elements, section_header, filename)
    
    def _create_chunk(self, text: str, elements: List[Dict], section_header: str,
                     filename: str, has_table: bool = None, is_partial: bool = False) -> Dict:
        """Create standardized chunk dictionary"""
        page_numbers = []
        element_types = []
        
        for element in elements:
            if element.get('page_number'):
                page_numbers.append(element['page_number'])
            element_types.append(element.get('type', 'Text'))
        
        if has_table is None:
            has_table = 'Table' in element_types
        
        has_image = 'Image' in element_types
        has_formula = 'Formula' in element_types
        has_list = any(t in element_types for t in ['ListItem', 'List', 'BulletedText'])
        parsed_header = self._parse_section_heading(section_header)
        
        return {
            'text': text.strip(),
            'filename': filename,
            'section_header': section_header,
            'section_number': parsed_header.get('section_number'),
            'section_title': parsed_header.get('section_title', ''),
            'section_path': section_header or "",
            'page_numbers': sorted(list(set(page_numbers))) if page_numbers else [],
            'element_types': list(set(element_types)),
            'element_count': len(elements),
            'has_table': has_table,
            'has_image': has_image,
            'has_formula': has_formula,
            'has_list': has_list,
            'is_partial': is_partial,
            'char_count': len(text),
            'estimated_tokens': len(text) // 4
        }

    def _parse_section_heading(self, heading: str) -> Dict[str, Optional[str]]:
        heading_text = (heading or "").strip()
        if not heading_text:
            return {"section_number": None, "section_title": ""}

        match = self._section_number_re.match(heading_text)
        if not match:
            return {"section_number": None, "section_title": heading_text}

        number = (match.group(1) or "").rstrip(".")
        title = (match.group(2) or "").strip()
        return {
            "section_number": number if number else None,
            "section_title": title or heading_text,
        }

    def _heading_from_text(self, text: str) -> Optional[str]:
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            match = self._markdown_heading_re.match(line)
            if match:
                return (match.group(1) or "").strip()
            return None
        return None

    def _is_heading_only_chunk(self, chunk: Dict[str, Any]) -> bool:
        text = str(chunk.get("text", "") or "").strip()
        if not text:
            return False
        raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        lines = [ln for ln in raw_lines if not ln.startswith("[Section: ")]
        if not lines:
            return False

        header = str(chunk.get("section_header", "") or "").strip()
        element_types = {
            str(t).strip() for t in (chunk.get("element_types", []) or []) if str(t).strip()
        }
        heading_like_types = {'Title', 'Header'}
        if element_types and element_types.issubset(heading_like_types):
            return True

        for line in lines:
            if self._markdown_heading_re.match(line):
                continue
            if header and line == header and len(line) <= 220:
                continue
            return False
        return True

    @staticmethod
    def _refresh_chunk_stats(chunk: Dict[str, Any]) -> None:
        text = str(chunk.get("text", "") or "").strip()
        chunk["text"] = text
        chunk["char_count"] = len(text)
        chunk["estimated_tokens"] = len(text) // 4

    def _merge_heading_only_chunks(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not chunks:
            return chunks

        merged: List[Dict[str, Any]] = []
        pending_headings: List[Dict[str, Any]] = []

        for chunk in chunks:
            if self._is_heading_only_chunk(chunk):
                pending_headings.append(chunk)
                continue

            if pending_headings:
                heading_lines = [str(h.get("text", "")).strip() for h in pending_headings if str(h.get("text", "")).strip()]
                heading_prefix = "\n\n".join(heading_lines).strip()
                if heading_prefix:
                    body = str(chunk.get("text", "")).strip()
                    if not body.startswith(heading_prefix):
                        chunk["text"] = f"{heading_prefix}\n\n{body}".strip()

                page_numbers: List[int] = []
                for h in pending_headings + [chunk]:
                    raw_pages = h.get("page_numbers", [])
                    if isinstance(raw_pages, list):
                        page_numbers.extend([int(p) for p in raw_pages if str(p).isdigit()])
                chunk["page_numbers"] = sorted(set(page_numbers))

                pending_header = self._heading_from_text(str(pending_headings[-1].get("text", "")))
                if pending_header:
                    chunk["section_header"] = pending_header

                pending_types: List[str] = []
                for h in pending_headings:
                    types = h.get("element_types", [])
                    if isinstance(types, list):
                        pending_types.extend([str(t) for t in types])
                own_types = chunk.get("element_types", [])
                if isinstance(own_types, list):
                    pending_types.extend([str(t) for t in own_types])
                chunk["element_types"] = sorted(set(pending_types))
                chunk["element_count"] = int(chunk.get("element_count", 0)) + sum(int(h.get("element_count", 0)) for h in pending_headings)
                pending_headings = []

            self._refresh_chunk_stats(chunk)
            merged.append(chunk)

        # Drop trailing heading-only chunks to avoid indexing orphan headings.

        return merged

    def _apply_chunk_overlap(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if self.overlap_chars <= 0 or not chunks:
            return chunks

        previous_text = ""
        for idx, chunk in enumerate(chunks):
            current_text = str(chunk.get("text", "")).strip()
            if idx == 0:
                previous_text = current_text
                continue

            if not current_text or self._is_heading_only_chunk(chunk):
                previous_text = current_text
                continue

            overlap = previous_text[-self.overlap_chars :].strip()
            if overlap and overlap not in current_text[: self.overlap_chars + 80]:
                chunk["text"] = f"{overlap}\n\n{current_text}".strip()
                self._refresh_chunk_stats(chunk)
            previous_text = str(chunk.get("text", "")).strip()

        return chunks

    def _apply_contextual_prefixes(
        self, chunks: List[Dict[str, Any]], filename: str
    ) -> List[Dict[str, Any]]:
        """Prepend a contextual prefix to each chunk for better retrieval."""
        for chunk in chunks:
            if self._is_heading_only_chunk(chunk):
                continue
            prefix = self._ctx_prefix_gen.generate(chunk, filename)
            if prefix:
                chunk["contextual_prefix"] = prefix
                chunk["text"] = f"[Context: {prefix}]\n{chunk['text']}"
                self._refresh_chunk_stats(chunk)
        return chunks

    def _propagate_section_context(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not chunks:
            return chunks

        section_stack: List[Dict[str, str]] = []
        for chunk in chunks:
            heading = str(chunk.get("section_header", "") or "").strip()
            if not heading:
                heading = self._heading_from_text(str(chunk.get("text", "") or "")) or ""
            parsed = self._parse_section_heading(heading)

            section_number = parsed.get("section_number")
            section_title = parsed.get("section_title", "")
            if section_number:
                level = section_number.count(".") + 1
                section_stack = section_stack[: level - 1]
                section_stack.append(
                    {
                        "section_number": section_number,
                        "section_title": section_title or heading,
                        "heading": heading or section_number,
                    }
                )

            if section_stack:
                active = section_stack[-1]
                chunk["section_number"] = active.get("section_number")
                chunk["section_title"] = active.get("section_title", "")
                chunk["section_path"] = " > ".join(s.get("heading", "") for s in section_stack if s.get("heading"))
                if not chunk.get("section_header"):
                    chunk["section_header"] = active.get("heading", "")
            else:
                chunk["section_number"] = section_number
                chunk["section_title"] = section_title
                chunk["section_path"] = heading

            section_path = str(chunk.get("section_path", "") or "").strip()
            text = str(chunk.get("text", "") or "").strip()
            if section_path and text and not text.startswith("[Section: "):
                chunk["text"] = f"[Section: {section_path}]\n{text}".strip()

            self._refresh_chunk_stats(chunk)

        return chunks
