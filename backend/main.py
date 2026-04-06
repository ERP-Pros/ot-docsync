"""
main.py — FastAPI Application Entry Point
==========================================
OT Document Sync & RAG Portal — Backend

This file defines all API routes and orchestrates the document upload pipeline.
The upload pipeline executes in a strict order:
  1. Rename files using the provided version number
  2. Insert BLOBs into the EWFP SQL database (insert-only)
  3. Push files to SharePoint and OneDrive via Microsoft Graph API
  4. Invalidate stale RAG embeddings from the previous version
  5. Chunk and embed the new PDF into Azure AI Search
  6. Write an entry to the Document_Audit_Log table

Security:
  - POST /api/documents/upload requires a valid Microsoft Entra ID JWT
    with the "Document.Admin" app role (enforced via auth.py dependency).
  - GET /api/updates/recent is intentionally open (read-only metadata only).

Environment:
  All credentials are read from environment variables. See .env.example.
  In production, these are sourced from Azure Key Vault via the App Service
  Managed Identity — no secrets are hardcoded anywhere.
"""

import os
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware

# Internal module imports
from auth import verify_admin_token
from rag_pipeline import invalidate_old_embeddings, chunk_and_embed_pdf
from storage import store_blobs_in_sql
from graph_api import push_to_sharepoint_and_onedrive
from audit_log import log_audit_transaction, fetch_recent_audit_logs

# ---------------------------------------------------------------------------
# App Initialization
# ---------------------------------------------------------------------------
app = FastAPI(
    title="OT Document Sync & RAG API",
    description="FedRAMP-compliant document distribution and RAG pipeline management.",
    version="1.0.0",
)

# ---------------------------------------------------------------------------
# CORS Configuration
# ---------------------------------------------------------------------------
# Restrict allowed origins to your deployed Static Web App URL.
# Update the list below before deploying to production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        os.getenv("FRONTEND_URL", "http://localhost:3000"),  # Dev fallback
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


# ---------------------------------------------------------------------------
# ROUTE: Document Upload (PROTECTED)
# ---------------------------------------------------------------------------
@app.post("/api/documents/upload")
async def process_document_update(
    docx_file: UploadFile = File(..., description="The new .docx version of the document."),
    pdf_file: UploadFile = File(..., description="The new .pdf version of the document."),
    version_number: str = Form(..., description="New version string, e.g. 'R14'."),
    original_filename: str = Form(
        ..., description="Base filename of the version being replaced, e.g. 'ProcessNameR13'."
    ),
    # Injecting verify_admin_token as a dependency enforces MSAL auth on this route.
    # If the token is missing, expired, or lacks the Document.Admin role, FastAPI
    # will return a 401 or 403 before this function body ever executes.
    token_payload: dict = Depends(verify_admin_token),
):
    """
    Receives a dual-format document upload (DOCX + PDF) from the Admin UI
    and orchestrates distribution to all storage systems and the RAG pipeline.

    Steps:
      1. Derive new filenames from the provided version number.
      2. Store both files as BLOBs in the EWFP SQL database (insert-only).
      3. Push both files to SharePoint and OneDrive via Microsoft Graph API.
      4. Delete the previous version's embeddings from Azure AI Search.
      5. Chunk and embed the new PDF, then upsert to Azure AI Search.
      6. Write a record to the Document_Audit_Log SQL table.

    The admin_user_id is extracted directly from the verified JWT payload —
    the frontend does NOT need to send this value separately.
    """

    # Extract the verified admin's email from the JWT.
    # "preferred_username" is the standard Entra ID claim for the UPN/email.
    admin_user_id = token_payload.get("preferred_username", "unknown-admin")

    try:
        # ------------------------------------------------------------------
        # Step 1: Derive New Filenames
        # ------------------------------------------------------------------
        # Filenames embed the version number (e.g., ProcessNameR13 → ProcessNameR14).
        # We strip the old version suffix by splitting on 'R' from the right,
        # then append the new version number provided by the admin.
        #
        # IMPORTANT: This logic assumes the version suffix is always "R" followed
        # by digits. Update this parsing if your naming convention differs.
        base_name = original_filename.rsplit("R", 1)[0]
        new_pdf_name = f"{base_name}{version_number}.pdf"
        new_docx_name = f"{base_name}{version_number}.docx"

        # Read file bytes into memory for downstream processing.
        # FastAPI streams uploads; we read them once here so all helpers
        # can reuse the same bytes without re-reading the stream.
        pdf_bytes = await pdf_file.read()
        docx_bytes = await docx_file.read()

        # ------------------------------------------------------------------
        # Step 2: SQL BLOB Storage (EWFP — Insert Only)
        # ------------------------------------------------------------------
        # Both Word and PDF formats are stored in the EWFP SQL database.
        # The EWFP is insert-only: old versions are NEVER deleted or overwritten.
        store_blobs_in_sql(
            docx_name=new_docx_name,
            docx_data=docx_bytes,
            pdf_name=new_pdf_name,
            pdf_data=pdf_bytes,
        )

        # ------------------------------------------------------------------
        # Step 3: Cloud Storage Distribution (SharePoint + OneDrive)
        # ------------------------------------------------------------------
        # Files are pushed to all active SharePoint and OneDrive locations
        # configured in graph_api.py. New files are added alongside old versions —
        # existing files are NOT removed.
        push_to_sharepoint_and_onedrive(
            docx_name=new_docx_name,
            docx_data=docx_bytes,
            pdf_name=new_pdf_name,
            pdf_data=pdf_bytes,
        )

        # ------------------------------------------------------------------
        # Step 4: RAG — Invalidate Old Embeddings
        # ------------------------------------------------------------------
        # CRITICAL: Before ingesting the new version, we must delete the old
        # version's chunks from Azure AI Search. Without this step, the LLM
        # will retrieve context from BOTH versions simultaneously, causing
        # contradictory or hallucinated responses.
        invalidate_old_embeddings(old_filename=f"{original_filename}.pdf")

        # ------------------------------------------------------------------
        # Step 5: RAG — Chunk, Embed, and Upsert New Document
        # ------------------------------------------------------------------
        # Only the PDF is used for RAG ingestion (one format is sufficient).
        # The PDF is sent to Azure AI Document Intelligence for structured
        # Markdown extraction, then split by section headers, enriched with
        # metadata, and embedded via Azure OpenAI.
        chunk_and_embed_pdf(pdf_bytes=pdf_bytes, source_filename=new_pdf_name)

        # ------------------------------------------------------------------
        # Step 6: Audit Logging
        # ------------------------------------------------------------------
        # Write a permanent record to the Document_Audit_Log table.
        # This log is the source of truth for the React polling endpoint.
        log_audit_transaction(
            original_filename=f"{original_filename}.pdf",
            new_filename=new_pdf_name,
            version_number=version_number,
            admin_user_id=admin_user_id,
        )

        return {
            "status": "success",
            "message": (
                f"Successfully distributed '{new_pdf_name}' to EWFP, SharePoint, "
                f"OneDrive, and updated the RAG index."
            ),
        }

    except Exception as e:
        # Log the full exception server-side.
        # In production, consider routing this to Azure Monitor / Application Insights.
        print(f"[ERROR] Document upload pipeline failed: {e}")
        raise HTTPException(
            status_code=500,
            detail=(
                "An error occurred during the upload pipeline. "
                "Please check server logs and retry."
            ),
        )


# ---------------------------------------------------------------------------
# ROUTE: Recent Updates Polling (OPEN — Read-Only)
# ---------------------------------------------------------------------------
@app.get("/api/updates/recent")
async def get_recent_updates(hours: int = 1):
    """
    Polling endpoint consumed by the React frontend (DocumentUpdateNotifier).

    Called every 60 minutes by each active user's browser. Returns a list of
    documents updated in the last `hours` window.

    This endpoint is intentionally unauthenticated (Option B design decision).
    It returns only filenames from the audit log — no file content, no BLOBs,
    no sensitive data. This avoids the complexity of silently refreshing MSAL
    tokens in the React background every hour.
    """
    recent_updates = fetch_recent_audit_logs(hours=hours)
    return {
        "updates_found": len(recent_updates) > 0,
        "documents": recent_updates,
    }


# ---------------------------------------------------------------------------
# ROUTE: Health Check (for Azure App Service probes)
# ---------------------------------------------------------------------------
@app.get("/health")
async def health_check():
    """
    Simple liveness endpoint used by Azure App Service health monitoring.
    Returns 200 OK if the application process is running.
    """
    return {"status": "healthy"}
