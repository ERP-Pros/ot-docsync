/**
 * AdminDocumentUpload.jsx — Secured Admin Upload Form
 * =====================================================
 * OT Document Sync & RAG Portal — Frontend
 *
 * This component renders the Admin document upload interface.
 * It is protected by Microsoft Entra ID authentication via MSAL.
 *
 * Auth Flow:
 *   1. If the user is not authenticated → show a "Sign In with Microsoft" button.
 *   2. User signs in via MSAL popup → Microsoft verifies credentials.
 *   3. On submit, acquireTokenSilent() fetches a fresh JWT right before the API call.
 *   4. The JWT is attached as "Authorization: Bearer <token>" on the POST request.
 *   5. FastAPI's verify_admin_token() middleware validates the token server-side.
 *   6. If the user lacks the Document.Admin role → FastAPI returns 403.
 *
 * Why acquireTokenSilent() is called at submit time (not on mount):
 *   Tokens expire (typically after 1 hour). Fetching the token at form load
 *   time and storing it in state risks using an expired token if the admin
 *   takes longer than 1 hour to fill out the form. Fetching right before
 *   submission ensures a fresh, valid token is always used. MSAL handles
 *   silent refresh transparently from its cache.
 *
 * Props: None
 */

import React, { useState } from 'react';
import { useMsal, useIsAuthenticated } from '@azure/msal-react';
import { InteractionRequiredAuthError } from '@azure/msal-browser';
import { apiRequest } from '../authConfig';

export default function AdminDocumentUpload() {
  // -------------------------------------------------------------------------
  // MSAL Hooks
  // -------------------------------------------------------------------------
  const { instance, accounts } = useMsal();
  const isAuthenticated = useIsAuthenticated();

  // -------------------------------------------------------------------------
  // Form State
  // -------------------------------------------------------------------------
  const [docxFile, setDocxFile] = useState(null);
  const [pdfFile, setPdfFile] = useState(null);
  const [versionNumber, setVersionNumber] = useState('');
  const [originalFilename, setOriginalFilename] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Status messages shown below the form
  // type: 'idle' | 'info' | 'success' | 'error'
  const [status, setStatus] = useState({ type: 'idle', message: '' });

  // -------------------------------------------------------------------------
  // Login Handler
  // -------------------------------------------------------------------------
  /**
   * Triggers a Microsoft login popup when the user clicks "Sign in with Microsoft".
   * MSAL handles the redirect flow, token exchange, and caching internally.
   */
  const handleLogin = () => {
    instance.loginPopup(apiRequest).catch((error) => {
      console.error('[MSAL] Login failed:', error);
      setStatus({ type: 'error', message: 'Sign-in failed. Please try again.' });
    });
  };

  // -------------------------------------------------------------------------
  // Unauthenticated State — Lock the UI
  // -------------------------------------------------------------------------
  if (!isAuthenticated) {
    return (
      <div className="max-w-2xl mx-auto p-8 bg-white rounded-lg shadow-md border border-gray-200 text-center">
        <div className="mb-6">
          <div className="text-5xl mb-4">🔒</div>
          <h2 className="text-2xl font-bold text-gray-800 mb-2">Admin Access Required</h2>
          <p className="text-gray-500 text-sm">
            You must sign in with your Microsoft account to access the document upload portal.
            Your account must have the <strong>Document.Admin</strong> role assigned in Azure.
          </p>
        </div>
        <button
          onClick={handleLogin}
          className="bg-blue-700 text-white font-semibold py-3 px-8 rounded-lg hover:bg-blue-800 transition-colors shadow"
        >
          Sign in with Microsoft
        </button>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // Form Submit Handler
  // -------------------------------------------------------------------------
  /**
   * Orchestrates the secured document upload:
   *   1. Validates that both files are selected.
   *   2. Silently acquires a fresh JWT from MSAL.
   *   3. Builds a multipart/form-data payload.
   *   4. POSTs to the FastAPI upload endpoint with the JWT in the header.
   *   5. Handles success/error states and resets the form on success.
   */
  const handleSubmit = async (e) => {
    e.preventDefault();

    // Client-side validation
    if (!docxFile || !pdfFile) {
      setStatus({ type: 'error', message: 'Please select both the .docx and .pdf files before submitting.' });
      return;
    }

    setIsSubmitting(true);
    setStatus({ type: 'info', message: 'Acquiring security token...' });

    try {
      // -----------------------------------------------------------------------
      // Step 1: Silently acquire a fresh JWT
      // -----------------------------------------------------------------------
      // acquireTokenSilent() checks MSAL's cache first. If the cached token
      // is still valid, it returns immediately. If expired, MSAL silently
      // refreshes it using the refresh token — no user interaction needed.
      const tokenResponse = await instance.acquireTokenSilent({
        ...apiRequest,
        account: accounts[0], // Use the first (and typically only) signed-in account
      });

      setStatus({ type: 'info', message: 'Uploading files and triggering RAG pipeline...' });

      // -----------------------------------------------------------------------
      // Step 2: Build multipart/form-data payload
      // -----------------------------------------------------------------------
      // FastAPI expects: docx_file, pdf_file, version_number, original_filename, admin_user_id
      // Do NOT set Content-Type manually — the browser sets the correct
      // multipart boundary automatically when body is a FormData object.
      const formData = new FormData();
      formData.append('docx_file', docxFile);
      formData.append('pdf_file', pdfFile);
      formData.append('version_number', versionNumber.trim());
      formData.append('original_filename', originalFilename.trim());
      // admin_user_id is derived from the JWT server-side, but we send the
      // username as a convenience so the server doesn't need to decode it twice.
      formData.append('admin_user_id', accounts[0].username);

      // -----------------------------------------------------------------------
      // Step 3: POST to the protected FastAPI endpoint
      // -----------------------------------------------------------------------
      const response = await fetch('/api/documents/upload', {
        method: 'POST',
        headers: {
          // Attach the verified JWT — FastAPI's auth middleware validates this
          'Authorization': `Bearer ${tokenResponse.accessToken}`,
        },
        body: formData,
      });

      // -----------------------------------------------------------------------
      // Step 4: Handle response
      // -----------------------------------------------------------------------
      if (!response.ok) {
        if (response.status === 403) {
          throw new Error('Access Denied: Your account does not have the Document.Admin role.');
        }
        if (response.status === 401) {
          throw new Error('Session expired. Please sign in again.');
        }
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || 'Upload failed. Please check the server logs.');
      }

      const result = await response.json();
      setStatus({ type: 'success', message: result.message });

      // Reset form fields on success
      setDocxFile(null);
      setPdfFile(null);
      setVersionNumber('');
      setOriginalFilename('');
      e.target.reset(); // Reset the actual HTML file inputs

    } catch (error) {
      if (error instanceof InteractionRequiredAuthError) {
        // Token is expired and cannot be silently refreshed (e.g., password changed).
        // Force a login popup to re-authenticate the user.
        instance.loginPopup(apiRequest);
      } else {
        console.error('[Upload Error]', error);
        setStatus({ type: 'error', message: error.message });
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  // -------------------------------------------------------------------------
  // Status Styling Helper
  // -------------------------------------------------------------------------
  const statusStyles = {
    idle: '',
    info: 'bg-blue-50 border border-blue-200 text-blue-800',
    success: 'bg-green-50 border border-green-200 text-green-800',
    error: 'bg-red-50 border border-red-200 text-red-800',
  };

  // -------------------------------------------------------------------------
  // Render — Authenticated Admin Form
  // -------------------------------------------------------------------------
  return (
    <div className="max-w-2xl mx-auto p-8 bg-white rounded-lg shadow-md border border-gray-200">

      {/* Header */}
      <div className="flex justify-between items-start mb-6">
        <div>
          <h2 className="text-2xl font-bold text-gray-800">Publish Document Update</h2>
          <p className="text-sm text-gray-500 mt-1">
            Distributes to EWFP SQL, SharePoint, OneDrive, and updates the RAG index.
          </p>
        </div>
        <div className="text-right text-xs text-gray-400">
          <div className="font-medium text-gray-600">{accounts[0]?.name}</div>
          <div>{accounts[0]?.username}</div>
        </div>
      </div>

      {/* Status Message */}
      {status.message && (
        <div className={`p-4 mb-6 rounded-lg text-sm font-medium ${statusStyles[status.type]}`}>
          {status.message}
        </div>
      )}

      {/* Upload Form */}
      <form onSubmit={handleSubmit} className="space-y-5">

        {/* Original Filename */}
        <div>
          <label className="block text-sm font-semibold text-gray-700 mb-1">
            Original Filename (version being replaced)
          </label>
          <input
            type="text"
            required
            placeholder="e.g., ProcessNameR13"
            value={originalFilename}
            onChange={(e) => setOriginalFilename(e.target.value)}
            className="block w-full p-3 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
          />
          <p className="text-xs text-gray-400 mt-1">
            Enter the base filename WITHOUT extension (e.g., "PumpManualR13", not "PumpManualR13.pdf")
          </p>
        </div>

        {/* New Version Number */}
        <div>
          <label className="block text-sm font-semibold text-gray-700 mb-1">
            New Version Number
          </label>
          <input
            type="text"
            required
            placeholder="e.g., R14"
            value={versionNumber}
            onChange={(e) => setVersionNumber(e.target.value)}
            className="block w-full p-3 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
          />
          <p className="text-xs text-gray-400 mt-1">
            The new file will be saved as [basename][version].pdf — e.g., "ProcessNameR14.pdf"
          </p>
        </div>

        {/* File Uploads — Side by Side */}
        <div className="grid grid-cols-2 gap-4">
          <div className="p-5 border-2 border-dashed border-gray-300 rounded-lg text-center hover:border-blue-400 transition-colors">
            <div className="text-3xl mb-2">📄</div>
            <label className="block text-sm font-semibold text-gray-700 mb-2">
              Word Document (.docx)
            </label>
            <input
              type="file"
              accept=".docx"
              required
              onChange={(e) => setDocxFile(e.target.files[0])}
              className="text-xs text-gray-500 w-full"
            />
            {docxFile && (
              <p className="text-xs text-green-600 mt-2 font-medium">✓ {docxFile.name}</p>
            )}
          </div>

          <div className="p-5 border-2 border-dashed border-gray-300 rounded-lg text-center hover:border-blue-400 transition-colors">
            <div className="text-3xl mb-2">📋</div>
            <label className="block text-sm font-semibold text-gray-700 mb-2">
              PDF Document (.pdf)
            </label>
            <input
              type="file"
              accept=".pdf"
              required
              onChange={(e) => setPdfFile(e.target.files[0])}
              className="text-xs text-gray-500 w-full"
            />
            {pdfFile && (
              <p className="text-xs text-green-600 mt-2 font-medium">✓ {pdfFile.name}</p>
            )}
          </div>
        </div>

        {/* Submit Button */}
        <button
          type="submit"
          disabled={isSubmitting}
          className="w-full bg-blue-700 text-white font-bold py-4 px-6 rounded-lg hover:bg-blue-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-sm text-base"
        >
          {isSubmitting ? (
            <span className="flex items-center justify-center gap-2">
              <span className="animate-spin">⟳</span> Processing...
            </span>
          ) : (
            '🚀 Distribute & Update RAG Index'
          )}
        </button>

      </form>

      {/* Informational footer */}
      <p className="text-xs text-gray-400 mt-5 text-center">
        This action will update EWFP SQL, SharePoint, OneDrive, and re-index the document in the RAG system.
        Old versions are preserved.
      </p>
    </div>
  );
}
