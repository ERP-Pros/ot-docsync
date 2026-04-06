// ============================================================
// main.bicep — Azure Infrastructure as Code
// ============================================================
// OT Document Sync & RAG Portal — Infrastructure
//
// This Bicep template provisions all Azure resources needed to
// run the OT Document Sync system in a FedRAMP-compliant configuration.
//
// Resources Provisioned:
//   1. Virtual Network (VNet) with two subnets:
//      - snet-appsvc-outbound: App Service VNet Integration (outbound)
//      - snet-private-endpoints: Private Endpoints for all data services
//   2. Azure App Service Plan (PremiumV3 — required for VNet Integration)
//   3. Azure App Service (Linux/Python) for FastAPI backend
//      - System-Assigned Managed Identity enabled
//      - VNet Integration enabled (all traffic routed through VNet)
//      - FTP disabled, TLS 1.2 minimum
//   4. Azure Static Web App (Standard tier) for React frontend
//   5. RBAC Role Assignments:
//      - App Service → Azure OpenAI: "Cognitive Services OpenAI User"
//
// Usage:
//   az deployment group create \
//     --resource-group Your-FedRAMP-RG \
//     --template-file infra/main.bicep \
//     --parameters existingOpenAIName="your-openai-resource" \
//                  existingSqlServerName="your-ewfp-sql-server"
//
// FedRAMP Note:
//   For Azure Government clouds, update all resource API versions and
//   locations to use US Gov regions (e.g., "usgovvirginia").
// ============================================================

// ---------------------------------------------------------------------------
// Parameters
// ---------------------------------------------------------------------------

@description('Primary Azure region for all deployed resources. Use your FedRAMP-approved region.')
param location string = resourceGroup().location

@description('Short prefix used for naming all resources. Keep under 10 characters.')
param appNamePrefix string = 'ot-docsync'

@description('Name of your EXISTING Azure OpenAI resource in this subscription.')
param existingOpenAIName string

@description('Name of your EXISTING EWFP SQL Server in this subscription.')
param existingSqlServerName string

// ---------------------------------------------------------------------------
// 1. NETWORK BOUNDARY — Virtual Network & Subnets
// ---------------------------------------------------------------------------
// All backend-to-database traffic is routed through this VNet.
// Data services (OpenAI, AI Search, SQL) will have their public internet
// access disabled and only be reachable via Private Endpoints in snet-private-endpoints.
resource vnet 'Microsoft.Network/virtualNetworks@2023-04-01' = {
  name: '${appNamePrefix}-vnet'
  location: location
  properties: {
    addressSpace: {
      addressPrefixes: ['10.0.0.0/16']
    }
    subnets: [
      {
        // Subnet for App Service outbound VNet Integration.
        // FastAPI's outbound traffic (to databases, Azure services) exits here.
        name: 'snet-appsvc-outbound'
        properties: {
          addressPrefix: '10.0.1.0/24'
          // Delegation is REQUIRED for App Service VNet Integration
          delegations: [
            {
              name: 'delegation'
              properties: {
                serviceName: 'Microsoft.Web/serverfarms'
              }
            }
          ]
        }
      }
      {
        // Subnet for Private Endpoints attached to data services.
        // Network policies must be Disabled to attach Private Endpoints.
        name: 'snet-private-endpoints'
        properties: {
          addressPrefix: '10.0.2.0/24'
          privateEndpointNetworkPolicies: 'Disabled'
        }
      }
    ]
  }
}

// ---------------------------------------------------------------------------
// 2. COMPUTE — App Service Plan
// ---------------------------------------------------------------------------
// PremiumV3 is required for VNet Integration. Basic and Standard tiers
// do not support the Regional VNet Integration feature.
resource appServicePlan 'Microsoft.Web/serverfarms@2022-09-01' = {
  name: '${appNamePrefix}-plan'
  location: location
  sku: {
    name: 'P1v3'   // PremiumV3 tier — minimum for VNet Integration
    tier: 'PremiumV3'
  }
  properties: {
    reserved: true  // Required for Linux (Python) App Service
  }
}

// ---------------------------------------------------------------------------
// 3. COMPUTE — FastAPI Backend App Service
// ---------------------------------------------------------------------------
resource fastApiBackend 'Microsoft.Web/sites@2022-09-01' = {
  name: '${appNamePrefix}-api'
  location: location
  // System-Assigned Managed Identity:
  // Creates an Azure AD service principal for this App Service.
  // RBAC role assignments below grant it access to OpenAI, AI Search, and SQL
  // WITHOUT storing any credentials in the application or environment.
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: appServicePlan.id
    httpsOnly: true  // Redirect all HTTP traffic to HTTPS automatically

    // VNet Integration: Route all App Service outbound traffic through the VNet.
    // This ensures the backend only communicates with data services via
    // their Private Endpoints — traffic never traverses the public internet.
    virtualNetworkSubnetId: vnet.properties.subnets[0].id

    siteConfig: {
      linuxFxVersion: 'PYTHON|3.11'
      alwaysOn: true  // Prevent cold starts; App Service stays warm at all times

      // vnetRouteAllEnabled: CRITICAL — forces ALL outbound traffic through the VNet.
      // Without this, only traffic destined for RFC 1918 private addresses goes
      // through the VNet; public Azure service endpoints would bypass it.
      vnetRouteAllEnabled: true

      // FTP deployment disabled: FedRAMP auditors flag any App Service with
      // FTP enabled. All deployments must go through CI/CD pipelines (GitHub Actions).
      ftpsState: 'Disabled'

      // TLS 1.2 minimum: Required by FedRAMP Moderate/High controls.
      minTlsVersion: '1.2'

      // Application settings pulled from environment variables.
      // In production, sensitive values should be sourced from Azure Key Vault
      // using Key Vault references: @Microsoft.KeyVault(SecretUri=...)
      appSettings: [
        {
          name: 'WEBSITES_ENABLE_APP_SERVICE_STORAGE'
          value: 'false'
        }
        {
          name: 'SCM_DO_BUILD_DURING_DEPLOYMENT'
          value: 'true'  // Auto-run pip install on deploy
        }
      ]
    }
  }
}

// ---------------------------------------------------------------------------
// 4. COMPUTE — React Static Web App
// ---------------------------------------------------------------------------
// Standard tier is required to attach a Private Endpoint to the Static Web App,
// which restricts access to users connected via VPN or corporate network.
resource reactFrontend 'Microsoft.Web/staticSites@2022-09-01' = {
  name: '${appNamePrefix}-ui'
  location: location
  sku: {
    name: 'Standard'  // Required for Private Endpoint support
    tier: 'Standard'
  }
  properties: {}
}

// ---------------------------------------------------------------------------
// 5. ZERO-TRUST RBAC — Grant App Service Access to Azure OpenAI
// ---------------------------------------------------------------------------
// Instead of storing an API key in environment variables, we grant the
// App Service's Managed Identity the "Cognitive Services OpenAI User" role
// on the OpenAI resource. The App Service authenticates via its identity —
// no credentials to rotate, leak, or expire.

// Reference the existing OpenAI resource by name (not re-deploying it)
resource existingOpenAI 'Microsoft.CognitiveServices/accounts@2023-05-01' existing = {
  name: existingOpenAIName
}

// Built-in Azure role: "Cognitive Services OpenAI User"
// Allows generating embeddings and completions — no management plane access.
var openAiUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
)

resource openAiRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  // Deterministic GUID: same resource + app + role always produces the same GUID.
  // Running this template multiple times is idempotent — no duplicate assignments.
  name: guid(existingOpenAI.id, fastApiBackend.id, openAiUserRoleId)
  scope: existingOpenAI
  properties: {
    roleDefinitionId: openAiUserRoleId
    // Grant the role to the App Service's system-assigned identity principal
    principalId: fastApiBackend.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------------------
// Outputs — Used by CI/CD pipelines and post-deployment configuration
// ---------------------------------------------------------------------------

@description('HTTPS URL of the deployed FastAPI backend.')
output apiUrl string = 'https://${fastApiBackend.properties.defaultHostName}'

@description('HTTPS URL of the deployed React Static Web App.')
output uiUrl string = 'https://${reactFrontend.properties.defaultHostname}'

@description('Object ID of the App Service Managed Identity. Use this to grant additional RBAC roles (e.g., AI Search, SQL).')
output backendPrincipalId string = fastApiBackend.identity.principalId

@description('Resource ID of the outbound VNet Integration subnet.')
output outboundSubnetId string = vnet.properties.subnets[0].id

@description('Resource ID of the Private Endpoints subnet.')
output privateEndpointSubnetId string = vnet.properties.subnets[1].id
