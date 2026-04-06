"""
graph_api.py — Microsoft Graph API Integration (SharePoint & OneDrive)
=======================================================================
OT Document Sync & RAG Portal — Backend

This module pushes new document versions to SharePoint and OneDrive
using the Microsoft Graph API.

Upload Behavior:
    Files are uploaded WITH their version number embedded in the filename
    (e.g., ProcessNameR14.pdf). Old versions (ProcessNameR13.pdf) are
    NEVER deleted. This ensures both SharePoint and OneDrive maintain
    a complete history alongside their native version history.

Authentication:
    Uses the OAuth 2.0 Client Credentials flow (app-only auth) via MSAL.
    The App Service's Managed Identity or a registered Azure AD App is
    granted "Files.ReadWrite.All" on the target SharePoint sites and
    OneDrive drives.

Target Locations:
    Configure your SharePoint site IDs and OneDrive drive IDs in the
    environment variables listed below. Multiple locations can be specified
    as comma-separated values (see SHAREPOINT_SITE_IDS).

Dependencies:
    pip install msal requests
"""

import os
import requests
import msal

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
TENANT_ID = os.getenv("AZURE_TENANT_ID")
GRAPH_CLIENT_ID = os.getenv("GRAPH_CLIENT_ID")       # App Registration with Files.ReadWrite.All
GRAPH_CLIENT_SECRET = os.getenv("GRAPH_CLIENT_SECRET")

# Microsoft Graph API base URL
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"

# Target SharePoint site IDs (comma-separated for multiple sites)
# Format: <tenant>.sharepoint.com,<site-id>,<web-id>
# Find via: GET /sites/<hostname>:/<site-path>
SHAREPOINT_SITE_IDS = os.getenv("SHAREPOINT_SITE_IDS", "").split(",")

# Target SharePoint folder path within each site's document library
SHAREPOINT_FOLDER_PATH = os.getenv("SHAREPOINT_FOLDER_PATH", "Active Documents")

# Target OneDrive drive IDs (comma-separated for multiple drives)
# Find via: GET /users/<userId>/drive or GET /groups/<groupId>/drive
ONEDRIVE_DRIVE_IDS = os.getenv("ONEDRIVE_DRIVE_IDS", "").split(",")

# Target OneDrive folder path within each drive
ONEDRIVE_FOLDER_PATH = os.getenv("ONEDRIVE_FOLDER_PATH", "Active Documents")


# ---------------------------------------------------------------------------
# Authentication — Client Credentials Flow
# ---------------------------------------------------------------------------
def _get_graph_access_token() -> str:
    """
    Acquires a Microsoft Graph API access token using the OAuth 2.0
    Client Credentials flow (app-only, no user interaction required).

    The token grants access to the Graph API on behalf of the application,
    using the Files.ReadWrite.All permission scope.

    Returns:
        A valid access token string.

    Raises:
        Exception: If MSAL fails to acquire a token (e.g., wrong credentials,
                   insufficient permissions).
    """
    authority = f"https://login.microsoftonline.com/{TENANT_ID}"

    # MSAL ConfidentialClientApplication for daemon/service authentication
    msal_app = msal.ConfidentialClientApplication(
        client_id=GRAPH_CLIENT_ID,
        client_credential=GRAPH_CLIENT_SECRET,
        authority=authority,
    )

    # Request token for the Microsoft Graph scope
    result = msal_app.acquire_token_for_client(
        scopes=["https://graph.microsoft.com/.default"]
    )

    if "access_token" not in result:
        error_description = result.get("error_description", "No error description provided.")
        raise Exception(f"Failed to acquire Graph API token: {error_description}")

    return result["access_token"]


# ---------------------------------------------------------------------------
# File Upload Helpers
# ---------------------------------------------------------------------------
def _upload_file_to_sharepoint(
    site_id: str,
    folder_path: str,
    filename: str,
    file_data: bytes,
    access_token: str,
) -> None:
    """
    Uploads a single file to a SharePoint document library folder
    using the Graph API's simple upload endpoint (< 4 MB files).

    For files larger than 4 MB, consider implementing the resumable
    upload session approach:
    https://learn.microsoft.com/en-us/graph/api/driveitem-createuploadsession

    Args:
        site_id:      SharePoint site ID string.
        folder_path:  Folder path within the default document library.
        filename:     Target filename to create in SharePoint.
        file_data:    Raw file bytes.
        access_token: Valid Graph API access token.
    """
    site_id = site_id.strip()
    if not site_id:
        return

    # Graph API PUT endpoint for simple file upload
    # This creates a new file or replaces an existing file with the same name.
    # Since we embed version numbers in filenames, this will always create
    # a NEW file (ProcessNameR14.pdf never overwrites ProcessNameR13.pdf).
    upload_url = (
        f"{GRAPH_BASE_URL}/sites/{site_id}/drive/root:/"
        f"{folder_path}/{filename}:/content"
    )

    response = requests.put(
        upload_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/octet-stream",
        },
        data=file_data,
        timeout=60,
    )

    if response.status_code not in (200, 201):
        raise Exception(
            f"SharePoint upload failed for site '{site_id}': "
            f"HTTP {response.status_code} — {response.text}"
        )

    print(f"[Graph] Uploaded '{filename}' to SharePoint site '{site_id}/{folder_path}'.")


def _upload_file_to_onedrive(
    drive_id: str,
    folder_path: str,
    filename: str,
    file_data: bytes,
    access_token: str,
) -> None:
    """
    Uploads a single file to a OneDrive drive folder using the Graph API.

    Args:
        drive_id:     OneDrive drive ID string.
        folder_path:  Folder path within the drive.
        filename:     Target filename to create in OneDrive.
        file_data:    Raw file bytes.
        access_token: Valid Graph API access token.
    """
    drive_id = drive_id.strip()
    if not drive_id:
        return

    upload_url = (
        f"{GRAPH_BASE_URL}/drives/{drive_id}/root:/"
        f"{folder_path}/{filename}:/content"
    )

    response = requests.put(
        upload_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/octet-stream",
        },
        data=file_data,
        timeout=60,
    )

    if response.status_code not in (200, 201):
        raise Exception(
            f"OneDrive upload failed for drive '{drive_id}': "
            f"HTTP {response.status_code} — {response.text}"
        )

    print(f"[Graph] Uploaded '{filename}' to OneDrive drive '{drive_id}/{folder_path}'.")


# ---------------------------------------------------------------------------
# Public Interface
# ---------------------------------------------------------------------------
def push_to_sharepoint_and_onedrive(
    docx_name: str,
    docx_data: bytes,
    pdf_name: str,
    pdf_data: bytes,
) -> None:
    """
    Distributes both DOCX and PDF files to all configured SharePoint
    sites and OneDrive drives.

    Acquires a single Graph API token and reuses it for all uploads
    in this call to minimize authentication overhead.

    Args:
        docx_name: Versioned .docx filename, e.g. "ProcessNameR14.docx"
        docx_data: Raw bytes of the .docx file.
        pdf_name:  Versioned .pdf filename, e.g. "ProcessNameR14.pdf"
        pdf_data:  Raw bytes of the .pdf file.

    Raises:
        Exception: If any individual upload fails. Propagated to main.py
                   for centralized error handling.
    """
    print(f"[Graph] Starting distribution for '{pdf_name}' to SharePoint and OneDrive...")

    # Acquire Graph API token once and reuse for all upload calls
    access_token = _get_graph_access_token()

    # Upload to all configured SharePoint sites
    for site_id in SHAREPOINT_SITE_IDS:
        _upload_file_to_sharepoint(site_id, SHAREPOINT_FOLDER_PATH, docx_name, docx_data, access_token)
        _upload_file_to_sharepoint(site_id, SHAREPOINT_FOLDER_PATH, pdf_name, pdf_data, access_token)

    # Upload to all configured OneDrive drives
    for drive_id in ONEDRIVE_DRIVE_IDS:
        _upload_file_to_onedrive(drive_id, ONEDRIVE_FOLDER_PATH, docx_name, docx_data, access_token)
        _upload_file_to_onedrive(drive_id, ONEDRIVE_FOLDER_PATH, pdf_name, pdf_data, access_token)

    print(f"[Graph] Distribution complete for '{pdf_name}'.")
