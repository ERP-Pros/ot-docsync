"""
storage.py — EWFP SQL Database BLOB Storage
=============================================
OT Document Sync & RAG Portal — Backend

This module handles inserting documents into the EWFP SQL database.

IMPORTANT — Insert-Only Design:
    The EWFP database is treated as an append-only archive.
    This module NEVER issues UPDATE or DELETE statements.
    Old document versions are permanently retained alongside new ones.
    File versioning is managed via the filename (ProcessNameR13 → ProcessNameR14),
    NOT by overwriting existing rows.

    This is enforced at the application layer here and should also be enforced
    at the database layer via a DENY DELETE / DENY UPDATE permission granted
    to the service account used for this application.

Database Connection:
    Uses pyodbc with a connection string assembled from environment variables.
    In production on Azure App Service, the Managed Identity authenticates
    to the SQL Server using Azure Active Directory — no password needed.

Dependencies:
    pip install pyodbc
"""

import os
import pyodbc
from typing import Optional

# ---------------------------------------------------------------------------
# Database Connection Configuration
# ---------------------------------------------------------------------------
# Assemble the connection string from environment variables.
# For Managed Identity authentication (recommended for FedRAMP), set
# AZURE_SQL_USE_MSI=true and the driver will handle auth via the
# App Service's system-assigned identity.
SQL_SERVER = os.getenv("EWFP_SQL_SERVER")       # e.g., "your-server.database.windows.net"
SQL_DATABASE = os.getenv("EWFP_SQL_DATABASE")   # e.g., "EWFP"
SQL_USERNAME = os.getenv("EWFP_SQL_USERNAME")   # Used only if not using Managed Identity
SQL_PASSWORD = os.getenv("EWFP_SQL_PASSWORD")   # Used only if not using Managed Identity
USE_MSI = os.getenv("AZURE_SQL_USE_MSI", "false").lower() == "true"


def _get_connection() -> pyodbc.Connection:
    """
    Returns a pyodbc connection to the EWFP SQL Server.

    Supports two authentication modes:
      - Managed Identity (USE_MSI=true): Recommended for Azure App Service.
        No credentials in environment; identity is authenticated via Azure AD.
      - Username/Password (USE_MSI=false): For local development or
        environments where Managed Identity is not yet configured.
    """
    if USE_MSI:
        # Managed Identity connection string (passwordless, FedRAMP preferred)
        conn_str = (
            f"Driver={{ODBC Driver 18 for SQL Server}};"
            f"Server={SQL_SERVER};"
            f"Database={SQL_DATABASE};"
            f"Authentication=ActiveDirectoryMsi;"
        )
    else:
        # Username/password connection string (local dev fallback)
        conn_str = (
            f"Driver={{ODBC Driver 18 for SQL Server}};"
            f"Server={SQL_SERVER};"
            f"Database={SQL_DATABASE};"
            f"UID={SQL_USERNAME};"
            f"PWD={SQL_PASSWORD};"
            f"Encrypt=yes;"
            f"TrustServerCertificate=no;"
        )
    return pyodbc.connect(conn_str)


# ---------------------------------------------------------------------------
# BLOB Storage — Insert Only
# ---------------------------------------------------------------------------
def store_blobs_in_sql(
    docx_name: str,
    docx_data: bytes,
    pdf_name: str,
    pdf_data: bytes,
) -> None:
    """
    Inserts both the DOCX and PDF file versions as BLOBs into the EWFP SQL database.

    The EWFP database stores two copies of every document:
      - One in Word (.docx) format for editing
      - One in PDF format for distribution and RAG ingestion

    Both are inserted as binary BLOB data alongside their filenames.
    This function NEVER deletes or updates existing records.

    Args:
        docx_name: New filename for the Word document, e.g. "ProcessNameR14.docx"
        docx_data: Raw bytes of the .docx file.
        pdf_name:  New filename for the PDF document, e.g. "ProcessNameR14.pdf"
        pdf_data:  Raw bytes of the .pdf file.

    Raises:
        Exception: Propagated to the caller (main.py) for centralized error handling.
    """
    # SQL INSERT statement — inserts a single row containing BOTH file formats.
    # Adjust column names to match your actual EWFP table schema.
    insert_sql = """
        INSERT INTO EWFP_Documents (
            Docx_Filename,
            Docx_FileBlob,
            Pdf_Filename,
            Pdf_FileBlob,
            Upload_Timestamp
        )
        VALUES (?, ?, ?, ?, GETDATE())
    """

    try:
        with _get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                insert_sql,
                docx_name,   # Docx_Filename
                docx_data,   # Docx_FileBlob (binary BLOB)
                pdf_name,    # Pdf_Filename
                pdf_data,    # Pdf_FileBlob (binary BLOB)
            )

            conn.commit()
            print(f"[SQL] Inserted '{docx_name}' and '{pdf_name}' into EWFP_Documents.")

    except pyodbc.Error as e:
        print(f"[SQL ERROR] Failed to insert BLOBs: {e}")
        raise
