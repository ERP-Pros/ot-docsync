# SQL Schema — Document Audit Log

This document defines the T-SQL schema for the `Document_Audit_Log` table
used by the OT Document Sync system.

The table is created inside the existing **EWFP SQL database** to avoid
spinning up a separate database or managing SQLite persistence in a cloud environment.

---

## Table: `Document_Audit_Log`

### Purpose

Serves two roles:

1. **Compliance record** — permanent, append-only log of every document update,
   including who uploaded it, when, and what changed.

2. **Notification source** — the React frontend polls this table every 60 minutes
   via `GET /api/updates/recent` to check for recent changes and notify active users.

### T-SQL Creation Script

```sql
-- Create the audit log table inside the EWFP database.
-- Run this once before deploying the application.

CREATE TABLE Document_Audit_Log (
    -- Auto-incrementing primary key for each update record.
    Update_ID          INT IDENTITY(1,1)  PRIMARY KEY,

    -- Full filename of the document version being replaced.
    -- e.g., "ProcessNameR13.pdf"
    -- NVARCHAR used (not VARCHAR) to safely handle filenames with
    -- special characters or international characters in document titles.
    Original_Filename  NVARCHAR(255)      NOT NULL,

    -- Full filename of the new document version being uploaded.
    -- e.g., "ProcessNameR14.pdf"
    New_Filename       NVARCHAR(255)      NOT NULL,

    -- Version string as entered by the admin in the React UI.
    -- e.g., "R14"
    Version_Number     NVARCHAR(50)       NOT NULL,

    -- Email or username of the admin who performed the upload.
    -- Sourced directly from the verified Microsoft Entra ID JWT claim
    -- "preferred_username" — cannot be spoofed by the frontend.
    -- e.g., "john.smith@company.com"
    Admin_User_ID      NVARCHAR(100)      NOT NULL,

    -- Timestamp of the upload, set automatically by SQL Server.
    -- DATETIME2 is used over DATETIME for higher precision and
    -- broader date range. DEFAULT GETDATE() ensures the timestamp
    -- is set by the database, not by the application — preventing
    -- clock skew issues between the App Service and SQL Server.
    Update_Timestamp   DATETIME2          DEFAULT GETDATE()
);
GO
```

### Performance Index

```sql
-- Non-clustered index on Update_Timestamp.
--
-- The React polling query filters on this column every hour:
--   WHERE Update_Timestamp >= DATEADD(hour, -1, GETDATE())
--
-- Without this index, SQL Server would scan the entire table on every poll.
-- With this index, the query runs in microseconds regardless of table size.
--
-- Create this index immediately after the table.
CREATE NONCLUSTERED INDEX IX_DocAuditLog_Timestamp
    ON Document_Audit_Log (Update_Timestamp DESC);
GO
```

---

## Column Reference

| Column | Type | Nullable | Description |
|---|---|---|---|
| `Update_ID` | `INT IDENTITY` | NOT NULL | Auto-incrementing PK |
| `Original_Filename` | `NVARCHAR(255)` | NOT NULL | Previous version filename (e.g., `ProcessNameR13.pdf`) |
| `New_Filename` | `NVARCHAR(255)` | NOT NULL | New version filename (e.g., `ProcessNameR14.pdf`) |
| `Version_Number` | `NVARCHAR(50)` | NOT NULL | Admin-entered version string (e.g., `R14`) |
| `Admin_User_ID` | `NVARCHAR(100)` | NOT NULL | Entra ID email of the uploading admin |
| `Update_Timestamp` | `DATETIME2` | NOT NULL | Auto-set by SQL Server at insert time |

---

## Sample Query — React Polling Endpoint

```sql
-- Returns all documents updated in the last 1 hour.
-- Parameterized with the hours offset (e.g., -1 for 1 hour ago).
-- Uses the IX_DocAuditLog_Timestamp index for O(log n) lookup.

SELECT
    Update_ID,
    Original_Filename,
    New_Filename,
    Version_Number,
    Admin_User_ID,
    Update_Timestamp
FROM Document_Audit_Log
WHERE Update_Timestamp >= DATEADD(hour, -1, GETDATE())
ORDER BY Update_Timestamp DESC;
```

---

## Security Notes

- The service account used by the FastAPI backend should have `INSERT` and `SELECT`
  permissions on this table only.
- `DELETE` and `UPDATE` permissions should be **explicitly denied** to maintain
  the tamper-evident nature of the audit log.
- Consider enabling SQL Server's built-in **Transparent Data Encryption (TDE)**
  on the EWFP database (required for FedRAMP Moderate and above).

```sql
-- Deny delete/update to the application service account (replace with your login name)
DENY DELETE ON Document_Audit_Log TO [ot-docsync-app-user];
DENY UPDATE ON Document_Audit_Log TO [ot-docsync-app-user];
```
