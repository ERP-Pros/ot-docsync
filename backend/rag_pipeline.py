"""
rag_pipeline.py — RAG Ingestion & Invalidation Pipeline
=========================================================
OT Document Sync & RAG Portal — Backend

This module handles all Retrieval-Augmented Generation (RAG) operations:

  1. invalidate_old_embeddings()
       Removes all vector chunks belonging to the old document version
       from Azure AI Search. This is CRITICAL — without this step, the
       LLM will hallucinate by pulling context from conflicting versions.

  2. chunk_and_embed_pdf()
       Converts the PDF to structured Markdown using Azure AI Document
       Intelligence, splits it by section headers, enriches each chunk
       with metadata (source, section path), generates vector embeddings
       via Azure OpenAI, and upserts them to Azure AI Search.

Chunking Strategy (OT-Optimized):
  Standard character-based chunking destroys the structure of OT manuals
  (tables get split, headings get separated from their content).

  Instead, we use a two-pass approach:
    Pass 1 — Azure AI Document Intelligence extracts Markdown, preserving
              table structure (| col | col |) and heading hierarchy (##).
    Pass 2 — We split by Markdown headers so Section 4.2.1 stays intact.

  Each chunk is then enriched:
    "Source: EDIG_Pump_R14.pdf | Section: 3.0 Maintenance > 3.2 Pressure Limits
     The maximum allowable pressure is 150 PSI..."

  This context injection ensures the LLM always knows which document and
  section a retrieved chunk came from.

Dependencies:
  pip install openai azure-search-documents azure-ai-documentintelligence
"""

import os
import re
from typing import List
from openai import AzureOpenAI
from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from azure.ai.documentintelligence import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeDocumentRequest

# ---------------------------------------------------------------------------
# Azure Client Initialization
# ---------------------------------------------------------------------------
# Credentials are pulled from environment variables set in Azure App Service.
# The App Service's Managed Identity grants access — no API keys needed if
# using DefaultAzureCredential. The key-based approach below is shown for
# clarity and compatibility with all Azure tiers.

AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT")
AZURE_SEARCH_ENDPOINT = os.getenv("AZURE_SEARCH_ENDPOINT")
AZURE_SEARCH_KEY = os.getenv("AZURE_SEARCH_KEY")
AZURE_DOC_INTEL_ENDPOINT = os.getenv("AZURE_DOC_INTEL_ENDPOINT")
AZURE_DOC_INTEL_KEY = os.getenv("AZURE_DOC_INTEL_KEY")
INDEX_NAME = os.getenv("AZURE_SEARCH_INDEX_NAME", "ot-manuals-index")
EMBEDDING_DEPLOYMENT = os.getenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-ada-002")

# Azure OpenAI client for generating vector embeddings
aoai_client = AzureOpenAI(
    api_key=os.getenv("AZURE_OPENAI_KEY"),
    api_version="2023-05-15",
    azure_endpoint=AZURE_OPENAI_ENDPOINT,
)

# Azure AI Search client for upsert and delete operations
search_client = SearchClient(
    endpoint=AZURE_SEARCH_ENDPOINT,
    index_name=INDEX_NAME,
    credential=AzureKeyCredential(AZURE_SEARCH_KEY),
)

# Azure AI Document Intelligence client for structured PDF extraction
doc_intel_client = DocumentIntelligenceClient(
    endpoint=AZURE_DOC_INTEL_ENDPOINT,
    credential=AzureKeyCredential(AZURE_DOC_INTEL_KEY),
)


# ---------------------------------------------------------------------------
# Step A: Invalidate Old Embeddings
# ---------------------------------------------------------------------------
def invalidate_old_embeddings(old_filename: str) -> None:
    """
    Deletes all vector chunks belonging to the previous document version
    from Azure AI Search.

    Why this is critical:
        Each document is chunked into many small pieces (e.g., 50–200 chunks).
        All chunks are tagged with a `source_filename` metadata field.
        When R14 is uploaded, R13's 150 chunks must be deleted so the LLM
        never retrieves conflicting information from both versions at once.

    Args:
        old_filename: The full filename of the version being replaced,
                      e.g. "ProcessNameR13.pdf". Must match the
                      `source_filename` field stored in the index.
    """
    print(f"[RAG] Invalidating old embeddings for: {old_filename}")

    # Search for all chunks tagged with the old filename.
    # The OData filter matches on the source_filename metadata field.
    results = search_client.search(
        search_text="*",
        filter=f"source_filename eq '{old_filename}'",
        select=["id"],  # We only need IDs to issue the delete command
    )

    # Collect chunk IDs to delete in one batch
    docs_to_delete = [{"id": doc["id"]} for doc in results]

    if docs_to_delete:
        search_client.delete_documents(documents=docs_to_delete)
        print(f"[RAG] Deleted {len(docs_to_delete)} chunks for '{old_filename}'.")
    else:
        print(f"[RAG] No existing chunks found for '{old_filename}'. Skipping delete.")


# ---------------------------------------------------------------------------
# Step B: Chunk and Embed New Document
# ---------------------------------------------------------------------------
def chunk_and_embed_pdf(pdf_bytes: bytes, source_filename: str) -> None:
    """
    Orchestrates the full RAG ingestion pipeline for a new PDF document.

    Steps:
      1. Extract structured Markdown from the PDF using Azure AI Document Intelligence.
      2. Split the Markdown by section headers (preserving table/section integrity).
      3. Enrich each chunk with source and section path metadata.
      4. Generate vector embeddings using Azure OpenAI.
      5. Upsert all enriched, vectorized chunks to Azure AI Search.

    Args:
        pdf_bytes:       Raw bytes of the new PDF document.
        source_filename: The new filename, e.g. "ProcessNameR14.pdf".
                         This is stored as metadata on every chunk so
                         invalidation can target it precisely.
    """
    print(f"[RAG] Starting ingestion pipeline for: {source_filename}")

    # ------------------------------------------------------------------
    # Step 1: Extract Markdown from PDF via Azure AI Document Intelligence
    # ------------------------------------------------------------------
    # The "prebuilt-layout" model extracts the document as structured Markdown,
    # preserving tables (| col | col |), headings (##), and lists.
    # This is far superior to raw text extraction for OT manuals.
    markdown_content = _extract_markdown_from_pdf(pdf_bytes)

    # ------------------------------------------------------------------
    # Step 2: Split by Markdown Headers
    # ------------------------------------------------------------------
    # We chunk by heading boundaries rather than by character count.
    # This keeps Section 4.2.1 together as one logical unit instead of
    # slicing a table or separating a heading from its content.
    chunks = _split_by_markdown_headers(markdown_content, source_filename)
    print(f"[RAG] Split '{source_filename}' into {len(chunks)} semantic chunks.")

    # ------------------------------------------------------------------
    # Step 3 & 4: Embed each chunk and build the document for the index
    # ------------------------------------------------------------------
    vector_docs = []
    for i, chunk in enumerate(chunks):
        embedding_vector = _generate_embedding(chunk["enriched_text"])

        vector_docs.append({
            # Unique ID for this chunk in the index.
            # Format: <filename>-chunk-<index> ensures deterministic IDs
            # so re-running ingestion upserts rather than duplicates.
            "id": f"{source_filename}-chunk-{i}",

            # CRITICAL metadata field — used by invalidate_old_embeddings()
            # to find and delete these chunks when the next version is uploaded.
            "source_filename": source_filename,

            # The section path helps the LLM understand document hierarchy
            # when this chunk is retrieved (e.g., "3.0 Maintenance > 3.2 Limits")
            "section_path": chunk["section_path"],

            # The human-readable content stored alongside the vector
            "content": chunk["enriched_text"],

            # The 1536-dimensional vector embedding for semantic search
            "content_vector": embedding_vector,
        })

    # ------------------------------------------------------------------
    # Step 5: Upsert to Azure AI Search
    # ------------------------------------------------------------------
    # upload_documents() performs an upsert: new chunks are inserted,
    # and any existing chunks with the same ID are overwritten.
    search_client.upload_documents(documents=vector_docs)
    print(f"[RAG] Successfully upserted {len(vector_docs)} chunks for '{source_filename}'.")


# ---------------------------------------------------------------------------
# Private Helper: PDF to Markdown via Document Intelligence
# ---------------------------------------------------------------------------
def _extract_markdown_from_pdf(pdf_bytes: bytes) -> str:
    """
    Sends the PDF to Azure AI Document Intelligence and returns the
    document content as structured Markdown.

    The "prebuilt-layout" model extracts:
      - Headings rendered as ## / ### Markdown headers
      - Tables rendered as | col | col | Markdown tables
      - Lists rendered as bullet points
      - Reading order is preserved across multi-column layouts

    Args:
        pdf_bytes: Raw PDF bytes.

    Returns:
        Full document content as a Markdown string.
    """
    poller = doc_intel_client.begin_analyze_document(
        "prebuilt-layout",
        AnalyzeDocumentRequest(bytes_source=pdf_bytes),
        output_content_format="markdown",  # Request Markdown output
    )
    result = poller.result()
    return result.content


# ---------------------------------------------------------------------------
# Private Helper: Split Markdown by Section Headers
# ---------------------------------------------------------------------------
def _split_by_markdown_headers(
    markdown_text: str, source_filename: str, max_tokens: int = 800, overlap_tokens: int = 120
) -> List[dict]:
    """
    Splits a Markdown document into semantic chunks based on heading boundaries.

    Primary split: By ## and ### headers (sections and subsections).
    Secondary split: Any section exceeding max_tokens is further split
                     with a 15% token overlap to avoid losing context
                     at chunk boundaries.

    Each chunk is enriched with:
      - The source document name
      - The full hierarchical heading path (e.g., "3.0 Maintenance > 3.2 Limits")

    This enrichment is the "secret weapon" for OT RAG accuracy — the LLM
    always knows which document and section a retrieved chunk belongs to.

    Args:
        markdown_text:   Full Markdown content from Document Intelligence.
        source_filename: Filename to embed in the enriched chunk text.
        max_tokens:      Approximate max tokens per chunk (default 800).
        overlap_tokens:  Token overlap between adjacent sub-chunks (default 120, ~15%).

    Returns:
        List of dicts with keys: "enriched_text", "section_path".
    """
    # Split on lines that start with ## or ### (section/subsection headers)
    # This regex keeps the header line attached to its content block.
    header_pattern = re.compile(r"(?=^#{2,3} )", re.MULTILINE)
    raw_sections = header_pattern.split(markdown_text)

    chunks = []
    current_h2 = "Introduction"  # Track the parent heading for path building
    current_h3 = None

    for section in raw_sections:
        section = section.strip()
        if not section:
            continue

        # Extract the heading from the first line
        lines = section.splitlines()
        heading_line = lines[0] if lines else ""
        content = "\n".join(lines[1:]).strip()

        # Update the section path tracker
        if heading_line.startswith("## "):
            current_h2 = heading_line.lstrip("# ").strip()
            current_h3 = None
        elif heading_line.startswith("### "):
            current_h3 = heading_line.lstrip("# ").strip()

        section_path = f"{current_h2} > {current_h3}" if current_h3 else current_h2

        # Build the enriched text that will be embedded.
        # Injecting source and section path ensures retrieval results are
        # always traceable back to their origin.
        enriched_text = (
            f"Source: {source_filename}\n"
            f"Section: {section_path}\n\n"
            f"{section}"
        )

        # If the enriched text is short enough, add it as a single chunk.
        # Approximate token count as word_count / 0.75 (rough heuristic).
        approx_tokens = len(enriched_text.split()) // 0.75
        if approx_tokens <= max_tokens:
            chunks.append({"enriched_text": enriched_text, "section_path": section_path})
        else:
            # Secondary split: Divide oversized sections into overlapping sub-chunks.
            sub_chunks = _split_with_overlap(enriched_text, max_tokens, overlap_tokens)
            for sub in sub_chunks:
                chunks.append({"enriched_text": sub, "section_path": section_path})

    return chunks


# ---------------------------------------------------------------------------
# Private Helper: Overlapping Sub-chunk Splitter
# ---------------------------------------------------------------------------
def _split_with_overlap(text: str, max_tokens: int, overlap_tokens: int) -> List[str]:
    """
    Splits a text block into smaller chunks with a token overlap.

    The overlap ensures that sentences at chunk boundaries are present in
    both adjacent chunks, preventing context loss when the split falls in
    the middle of a meaningful passage.

    Args:
        text:           The text to split.
        max_tokens:     Approximate maximum tokens per chunk.
        overlap_tokens: Number of tokens to repeat between adjacent chunks.

    Returns:
        List of text strings.
    """
    words = text.split()
    # Rough conversion: tokens ≈ words / 0.75
    words_per_chunk = int(max_tokens * 0.75)
    overlap_words = int(overlap_tokens * 0.75)

    chunks = []
    start = 0
    while start < len(words):
        end = start + words_per_chunk
        chunk_words = words[start:end]
        chunks.append(" ".join(chunk_words))
        # Advance by chunk size minus the overlap so the next chunk
        # starts partway through the previous chunk's tail.
        start += words_per_chunk - overlap_words

    return chunks


# ---------------------------------------------------------------------------
# Private Helper: Embedding Generation
# ---------------------------------------------------------------------------
def _generate_embedding(text: str) -> List[float]:
    """
    Generates a vector embedding for a text chunk using Azure OpenAI.

    Args:
        text: The enriched chunk text to embed.

    Returns:
        A list of floats representing the 1536-dimensional embedding vector.
    """
    response = aoai_client.embeddings.create(
        input=text,
        model=EMBEDDING_DEPLOYMENT,  # Must match your Azure OpenAI deployment name
    )
    return response.data[0].embedding
