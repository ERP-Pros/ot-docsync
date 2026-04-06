# Setup Guide — OT Document Sync & RAG Portal

This guide walks through the complete environment setup from zero to a running local
development environment and a production Azure deployment.

---

## Prerequisites

Before starting, ensure you have the following installed and configured:

| Tool | Version | Purpose |
|---|---|---|
| Python | 3.11+ | Backend runtime |
| Node.js | 18+ | Frontend build |
| Azure CLI | Latest | Infrastructure deployment |
| Git | Any | Source control |
| ODBC Driver 18 | Latest | SQL Server connectivity |

### Install ODBC Driver 18 (required for pyodbc)

**macOS:**
```bash
brew install msodbcsql18
```

**Ubuntu/Debian:**
```bash
curl https://packages.microsoft.com/keys/microsoft.asc | sudo apt-key add -
curl https://packages.microsoft.com/config/ubuntu/22.04/prod.list | sudo tee /etc/apt/sources.list.d/mssql-release.list
sudo apt-get update
sudo ACCEPT_EULA=Y apt-get install -y msodbcsql18
```

**Windows:** Download from [Microsoft's ODBC Driver page](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server).

---

## Part 1 — Azure App Registrations (One-Time Setup)

You need **two** App Registrations in Azure Entra ID: one for the React frontend and one for the FastAPI backend.

### 1A. Register the Backend API

1. Go to **Azure Portal → Entra ID → App Registrations → New Registration**
2. Name: `ot-docsync-api`
3. Supported account types: **Single tenant**
4. Click **Register** — note the **Application (client) ID** and **Directory (tenant) ID**

**Expose an API scope:**
1. In the backend App Registration, click **Expose an API**
2. Set the Application ID URI: `api://<BACKEND_CLIENT_ID>`
3. Click **Add a scope**:
   - Scope name: `access_as_user`
   - Who can consent: Admins and users
   - Admin consent display name: `Access OT Document Sync API`
   - Click **Add scope**

**Create the Document.Admin App Role:**
1. Click **App Roles → Create app role**
   - Display name: `Document Admin`
   - Allowed member types: `Users/Groups`
   - Value: `Document.Admin` ← must match exactly
   - Description: `Can upload and distribute OT document updates`
   - Click **Apply**

**Assign the role to admin users:**
1. Go to **Entra ID → Enterprise Applications → ot-docsync-api**
2. Click **Users and Groups → Add user/group**
3. Select the users who should have admin access
4. Select the `Document Admin` role → Assign

### 1B. Register the Frontend App

1. Go to **App Registrations → New Registration**
2. Name: `ot-docsync-ui`
3. Supported account types: **Single tenant**
4. Redirect URI: **Single-page application (SPA)** → `http://localhost:3000`
5. Click **Register** — note the **Application (client) ID**

**Add production redirect URI (after deploying the Static Web App):**
1. In the frontend App Registration, click **Authentication**
2. Add another Redirect URI: `https://<your-static-web-app-url>`

**Grant API permission:**
1. Click **API permissions → Add a permission → My APIs**
2. Select `ot-docsync-api`
3. Select the `access_as_user` scope → **Add permissions**
4. Click **Grant admin consent for [your tenant]** → Confirm

---

## Part 2 — Provision Azure Infrastructure

```bash
# Log in to your FedRAMP Azure tenant
az login --tenant <YOUR_TENANT_ID>

# Set your subscription
az account set --subscription <YOUR_SUBSCRIPTION_ID>

# Create a resource group (if it doesn't exist)
az group create --name ot-docsync-rg --location eastus

# Deploy the Bicep template
# Replace the parameter values with your actual resource names
az deployment group create \
  --resource-group ot-docsync-rg \
  --template-file infra/main.bicep \
  --parameters \
    appNamePrefix="ot-docsync" \
    existingOpenAIName="your-azure-openai-resource-name" \
    existingSqlServerName="your-ewfp-sql-server-name"
```

Note the outputs from the deployment — you'll need the `backendPrincipalId` to
grant additional RBAC roles in the next step.

### Grant Additional RBAC Roles

The Bicep template grants the App Service access to Azure OpenAI automatically.
Grant access to Azure AI Search and SQL manually:

```bash
# Get the App Service Principal ID from Bicep output
PRINCIPAL_ID="<backendPrincipalId from Bicep output>"

# Grant "Search Index Data Contributor" on Azure AI Search
AI_SEARCH_RESOURCE_ID=$(az search service show \
  --name <your-search-resource> \
  --resource-group ot-docsync-rg \
  --query id -o tsv)

az role assignment create \
  --assignee $PRINCIPAL_ID \
  --role "Search Index Data Contributor" \
  --scope $AI_SEARCH_RESOURCE_ID

# Grant SQL access via Azure Active Directory admin (set on the SQL server)
# Then run this SQL as an AAD admin on the EWFP database:
# CREATE USER [ot-docsync-api] FROM EXTERNAL PROVIDER;
# ALTER ROLE db_datawriter ADD MEMBER [ot-docsync-api];
# ALTER ROLE db_datareader ADD MEMBER [ot-docsync-api];
```

---

## Part 3 — Database Setup

Run the SQL schema script against your EWFP database.

```bash
# Connect using sqlcmd (Azure AD auth)
sqlcmd -S <your-server>.database.windows.net \
       -d EWFP \
       -G \
       -Q "$(cat docs/SQL_SCHEMA.md | grep -A 30 'CREATE TABLE')"
```

Or copy the `CREATE TABLE` and `CREATE INDEX` statements from `docs/SQL_SCHEMA.md`
and execute them in Azure Data Studio or SQL Server Management Studio (SSMS).

---

## Part 4 — Local Development Setup

### Backend

```bash
cd backend

# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate       # macOS/Linux
# .venv\Scripts\activate        # Windows

# Install dependencies
pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Edit .env with your Azure resource values

# Run the FastAPI development server
uvicorn main:app --reload --port 8000
```

The API will be available at `http://localhost:8000`.
Interactive API docs (Swagger UI) are at `http://localhost:8000/docs`.

### Frontend

```bash
cd frontend

# Install Node dependencies
npm install

# Configure environment variables
cp .env.example .env
# Edit .env with your App Registration client IDs

# Start the React development server
npm start
```

The React app will open at `http://localhost:3000`.

---

## Part 5 — CI/CD Deployment (GitHub Actions)

### Backend Deployment

1. In the Azure Portal, go to your App Service → **Deployment Center**
2. Select **GitHub Actions** as the source
3. Authorize GitHub and select your repository and branch
4. Azure will create `.github/workflows/deploy-backend.yml` automatically,
   or use the pre-configured workflow in this repo.

### Frontend Deployment

1. In the Azure Portal, go to your Static Web App → **Deployment**
2. Select **GitHub Actions** and link your repository
3. Azure will inject a `AZURE_STATIC_WEB_APPS_API_TOKEN` secret into your
   GitHub repository automatically.

### Set GitHub Secrets

Go to **GitHub → Settings → Secrets and Variables → Actions → New repository secret** and add:

| Secret Name | Value |
|---|---|
| `AZURE_WEBAPP_PUBLISH_PROFILE` | Download from App Service → Get publish profile |
| `AZURE_STATIC_WEB_APPS_API_TOKEN` | Auto-added by Static Web App setup |

---

## Part 6 — Post-Deployment Verification

```bash
# 1. Check backend health endpoint
curl https://<your-app-service>.azurewebsites.net/health
# Expected: {"status": "healthy"}

# 2. Check polling endpoint (should return empty list if no recent uploads)
curl https://<your-app-service>.azurewebsites.net/api/updates/recent
# Expected: {"updates_found": false, "documents": []}

# 3. Verify the React app loads and shows "Sign in with Microsoft"
# Open https://<your-static-web-app>.azurestaticapps.net in a browser
```

---

## Troubleshooting

**"ODBC Driver not found" error in local dev:**
Ensure ODBC Driver 18 is installed (see Prerequisites) and the driver name in
`storage.py` matches your installed version exactly.

**403 Forbidden on upload:**
The signed-in user does not have the `Document.Admin` role assigned.
Go to Entra ID → Enterprise Applications → ot-docsync-api → Users and Groups,
and assign the Document Admin role to the user.

**Token audience mismatch (401):**
The `AZURE_CLIENT_ID` in `backend/.env` must match the **backend** App Registration
client ID, not the frontend. Double-check both `.env` files.

**SharePoint/OneDrive upload fails:**
Verify the `GRAPH_CLIENT_ID` App Registration has `Files.ReadWrite.All` permission
granted with admin consent. Also verify the `SHAREPOINT_SITE_IDS` and
`ONEDRIVE_DRIVE_IDS` values are correct (see comments in `backend/.env.example`
for how to find them via the Graph API).

**RAG chunks not found after upload:**
Ensure the Azure AI Search index has a `source_filename` field defined as
`filterable: true`. Without the filterable attribute, the OData filter in
`invalidate_old_embeddings()` will return zero results.
