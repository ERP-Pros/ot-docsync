/**
 * authConfig.js — Microsoft MSAL Configuration
 * ===============================================
 * OT Document Sync & RAG Portal — Frontend
 *
 * This file centralizes all Microsoft Authentication Library (MSAL)
 * configuration. Import msalConfig and apiRequest wherever auth is needed.
 *
 * Setup Checklist:
 *   1. Register a FRONTEND App in Azure Portal → Entra ID → App Registrations.
 *      Set the Redirect URI to your Static Web App URL (and http://localhost:3000 for dev).
 *   2. Register a BACKEND App (if not done already) and expose a scope
 *      via "Expose an API" → "access_as_user".
 *   3. In the FRONTEND App registration, add an API Permission for the
 *      backend scope (api://<BACKEND_CLIENT_ID>/access_as_user).
 *   4. Grant admin consent for the permission in your tenant.
 *
 * FedRAMP Note:
 *   If using Azure Government, change login.microsoftonline.com → login.microsoftonline.us
 *   and update all Graph API URLs in graph_api.py accordingly.
 */

export const msalConfig = {
  auth: {
    /**
     * clientId: The Application (client) ID of the FRONTEND App Registration.
     * Set this in your .env file as REACT_APP_MSAL_CLIENT_ID.
     * Never hardcode client IDs in source code that could be public.
     */
    clientId: process.env.REACT_APP_MSAL_CLIENT_ID,

    /**
     * authority: Your Entra ID tenant's login URL.
     * For Azure Government (FedRAMP), replace .com with .us
     */
    authority: `https://login.microsoftonline.com/${process.env.REACT_APP_TENANT_ID}`,

    /**
     * redirectUri: Where Azure redirects the browser after a successful login.
     * Must EXACTLY match a Redirect URI configured in the App Registration.
     * "/" works for both localhost:3000 and the deployed Static Web App URL.
     */
    redirectUri: '/',
  },

  cache: {
    /**
     * cacheLocation:
     *   - "sessionStorage": Token is cleared when the browser tab closes.
     *                       Safer for shared/kiosk computers.
     *   - "localStorage":   Token persists across tabs and browser restarts.
     *                       More convenient for dedicated workstations.
     *
     * For a FedRAMP OT environment with dedicated workstations, "localStorage"
     * is the better UX choice. Change to "sessionStorage" for shared computers.
     */
    cacheLocation: 'localStorage',

    /**
     * storeAuthStateInCookie: Set to true ONLY if you need to support
     * IE11 or cross-iframe redirects. Leave false for modern browsers.
     */
    storeAuthStateInCookie: false,
  },
};

/**
 * apiRequest — Scopes to request when acquiring tokens for the FastAPI backend.
 *
 * The scope string must EXACTLY match the scope exposed in the Backend
 * App Registration under "Expose an API".
 *
 * Format: api://<BACKEND_APP_CLIENT_ID>/access_as_user
 */
export const apiRequest = {
  scopes: [
    `api://${process.env.REACT_APP_BACKEND_CLIENT_ID}/access_as_user`,
  ],
};
