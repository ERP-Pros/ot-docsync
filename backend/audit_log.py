"""
audit_log.py — Document Audit Log Database Operations
======================================================
OT Document Sync & RAG Portal — Backend

This module handles all read/write operations for the Document_Audit_Log
table in the EWFP SQL database.

The audit log serves two purposes:
  1. Compliance: Provides a permanent, tamper-evident record of every
     document update — who uploaded it, when, and what changed.
  2. Notifications: Powers the React polling endpoint (/api/updates/recent),
     which users' browsers query every 60 minutes to check for updates.

Table Schema (also in docs/SQL_SCHEMA.md):
  Document_Audit_Log (
    Update_ID          INT IDENTITY(1,1) PRIMARY KEY,
    Original_Filename  NVARCHAR(255) NOT NULL,
    New_Filename       NVARCHAR(255) NOT NULL,
    Version_Number     NVARCHAR(50)  NOT NULL,
    Admin_User_ID      NVARCHAR(100) NOT NULL,
    Update_Timestamp   DATETIME2     DEFAULT GETDATE()
  )

Dependencies:
    pip install pyodbc
"""

import os
import pyodbc
from typing import List, Dict
from datetime import datetime, timedelta, timezone

# Reuse the connection helper from storage.py to avoid duplicating
# connection string logic across modules.
from storage import _get_connection


# ---------------------------------------------------------------------------
# Write: Log an Upload Transaction
# ---------------------------------------------------------------------------
def log_audit_transaction(
    original_filename: str,
    new_filename: str,
    version_number: str,
    admin_user_id: str,
) -> None:
    """
    Inserts a new record into Document_Audit_Log after a successful upload.

    Called as the final step in the upload pipeline (main.py) once all
    storage and RAG operations have completed successfully.

    The Update_Timestamp is set by the database using DEFAULT GETDATE()
    so that the timestamp is always authoritative and cannot be spoofed
    by the application layer.

    Args:
        original_filename: Full filename of the replaced version, e.g. "ProcessNameR13.pdf"
        new_filename:      Full filename of the new version, e.g. "ProcessNameR14.pdf"
        version_number:    Version string as entered by the admin, e.g. "R14"
        admin_user_id:     Email or username of the admin from the verified JWT,
                           e.g. "john.smith@company.com"
    """
    insert_sql = """
        INSERT INTO Document_Audit_Log (
            Original_Filename,
            New_Filename,
            Version_Number,
            Admin_User_ID
        )
        VALUES (?, ?, ?, ?)
    """
    # Note: Update_Timestamp is intentionally omitted — SQL Server fills it
    # automatically via DEFAULT GETDATE() defined in the schema.

    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(insert_sql, original_filename, new_filename, version_number, admin_user_id)
            conn.commit()
            print(f"[AuditLog] Logged update: '{original_filename}' → '{new_filename}' by {admin_user_id}.")
    except pyodbc.Error as e:
        # Log the error but don't re-raise — a logging failure should not
        # undo a successful file distribution. The admin should be alerted
        # via Azure Monitor if audit writes fail repeatedly.
        print(f"[AuditLog ERROR] Failed to write audit record: {e}")


# ---------------------------------------------------------------------------
# Read: Fetch Recent Updates for React Polling
# ---------------------------------------------------------------------------
def fetch_recent_audit_logs(hours: int = 1) -> List[Dict[str, str]]:
    """
    Retrieves all audit log records created within the last `hours` window.

    Called by the GET /api/updates/recent endpoint, which is polled by
    the React DocumentUpdateNotifier every 60 minutes.

    The query uses the indexed Update_Timestamp column for near-zero
    database cost on large audit tables (see IX_DocAuditLog_Timestamp index).

    Args:
        hours: How far back to look (default: 1 hour to match polling interval).

    Returns:
        A list of dicts with keys matching the React component's expected shape:
          [
            {
              "Update_ID": "42",
              "Original_Filename": "ProcessNameR13.pdf",
              "New_Filename": "ProcessNameR14.pdf",
              "Version_Number": "R14",
              "Admin_User_ID": "john.smith@company.com",
              "Update_Timestamp": "2025-10-15T14:32:00"
            },
            ...
          ]
    """
    # T-SQL query: fetch records updated in the last N hours.
    # DATEADD(hour, -N, GETDATE()) leverages the non-clustered index on
    # Update_Timestamp so this query doesn't scan the full table.
    select_sql = """
        SELECT
            Update_ID,
            Original_Filename,
            New_Filename,
            Version_Number,
            Admin_User_ID,
            Update_Timestamp
        FROM Document_Audit_Log
        WHERE Update_Timestamp >= DATEADD(hour, ?, GETDATE())
        ORDER BY Update_Timestamp DESC
    """
    # Pass as negative integer: DATEADD(hour, -1, GETDATE()) = 1 hour ago
    hours_offset = -abs(hours)

    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(select_sql, hours_offset)
            rows = cursor.fetchall()
            columns = [col[0] for col in cursor.description]

            # Convert each row into a serializable dict for JSON response
            return [
                {col: str(val) if val is not None else None for col, val in zip(columns, row)}
                for row in rows
            ]

    except pyodbc.Error as e:
        # On read failure, return an empty list so the polling endpoint
        # degrades gracefully instead of returning a 500 to all active users.
        print(f"[AuditLog ERROR] Failed to fetch recent logs: {e}")
        return []
