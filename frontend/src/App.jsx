/**
 * App.jsx — Root React Application Component
 * ============================================
 * OT Document Sync & RAG Portal — Frontend
 *
 * This is the top-level component that wraps the entire application
 * in Microsoft's MsalProvider. MsalProvider makes the authentication
 * state (user, token, accounts) available to all child components via
 * the useMsal() and useIsAuthenticated() hooks.
 *
 * Structure:
 *   <MsalProvider>           ← MSAL auth context (must wrap everything)
 *     <DocumentUpdateNotifier>  ← Polls for updates every 1 hour (global banner)
 *     <AdminDocumentUpload>     ← The secured admin upload form
 *   </MsalProvider>
 *
 * To add routing (multiple pages/roles), wrap the content below in
 * React Router and conditionally render components based on user roles
 * extracted from token_payload.roles via useMsal().
 */

import React from 'react';
import { PublicClientApplication } from '@azure/msal-browser';
import { MsalProvider } from '@azure/msal-react';
import { msalConfig } from './authConfig';
import AdminDocumentUpload from './components/AdminDocumentUpload';
import DocumentUpdateNotifier from './components/DocumentUpdateNotifier';

// ---------------------------------------------------------------------------
// MSAL Instance Initialization
// ---------------------------------------------------------------------------
// The PublicClientApplication must be created OUTSIDE the component tree.
// Creating it inside the component would re-instantiate MSAL on every render,
// clearing the token cache and forcing re-authentication constantly.
const msalInstance = new PublicClientApplication(msalConfig);

/**
 * App — Root component.
 *
 * activeContextFiles:
 *   If your RAG system tracks which documents are currently loaded into
 *   a user's session, pass those filenames as an array to DocumentUpdateNotifier.
 *   This enables targeted notifications ("The file you're working with was updated").
 *   If unknown, leave it as [] — the notifier will fall back to showing a
 *   general "documents were updated today" banner instead.
 */
export default function App() {
  // TODO: Replace [] with the actual list of filenames in the user's current
  // RAG session context, if your system supports session tracking.
  const activeContextFiles = [];

  return (
    <MsalProvider instance={msalInstance}>
      <div className="min-h-screen bg-gray-50">

        {/* ----------------------------------------------------------------
            Top Navigation Bar
        ---------------------------------------------------------------- */}
        <nav className="bg-blue-900 text-white px-8 py-4 flex items-center justify-between shadow-md">
          <div>
            <h1 className="text-xl font-bold tracking-wide">OT Document Management Portal</h1>
            <p className="text-blue-300 text-xs mt-0.5">FedRAMP Secure · Azure OpenAI RAG</p>
          </div>
          <span className="text-sm text-blue-200">Admin Panel</span>
        </nav>

        {/* ----------------------------------------------------------------
            Global Update Notification Banner
            Polls GET /api/updates/recent every 60 minutes.
            Renders null (nothing) when there are no recent updates.
        ---------------------------------------------------------------- */}
        <DocumentUpdateNotifier activeContextFiles={activeContextFiles} />

        {/* ----------------------------------------------------------------
            Main Content
        ---------------------------------------------------------------- */}
        <main className="max-w-3xl mx-auto py-10 px-4">
          <AdminDocumentUpload />
        </main>

      </div>
    </MsalProvider>
  );
}
