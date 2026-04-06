/**
 * DocumentUpdateNotifier.jsx — Polling-Based Update Notification Banner
 * =======================================================================
 * OT Document Sync & RAG Portal — Frontend
 *
 * This component silently polls the backend every 60 minutes to check
 * whether any documents have been updated. If updates are found that
 * affect the user's current session, a dismissible notification banner
 * is displayed at the top of the application.
 *
 * Design Decisions:
 *
 *   Polling vs. WebSockets:
 *     WebSockets would provide instant push notifications but require
 *     persistent server connections and additional FedRAMP-compliant
 *     infrastructure. Polling every 60 minutes matches the use case
 *     (documents are updated infrequently) and puts near-zero load on
 *     the backend while satisfying the notification requirement.
 *
 *   Two Notification Modes:
 *     Primary (targeted): If your system can identify which documents are
 *       in the user's current RAG session context (via activeContextFiles
 *       prop), this component shows a specific "the file you're using was
 *       updated" message.
 *     Fallback (general): If activeContextFiles is empty or unknown, the
 *       banner defaults to showing a general "these documents were updated
 *       today" message for all active users.
 *
 *   Unauthenticated Access:
 *     This component does NOT require authentication. The /api/updates/recent
 *     endpoint is intentionally open (read-only metadata, no file content).
 *     This eliminates the complexity of silent MSAL token refresh in a
 *     background polling loop.
 *
 * Props:
 *   activeContextFiles {string[]}  List of filenames currently in the user's
 *                                   RAG session context. Pass [] if unknown.
 */

import React, { useState, useEffect } from 'react';

export default function DocumentUpdateNotifier({ activeContextFiles = [] }) {
  // List of update records returned by the polling endpoint
  const [recentUpdates, setRecentUpdates] = useState([]);

  // Controls whether the banner is visible
  const [showBanner, setShowBanner] = useState(false);

  // ---------------------------------------------------------------------------
  // Polling Effect
  // ---------------------------------------------------------------------------
  useEffect(() => {
    /**
     * checkForUpdates — Polls the backend for documents updated in the last hour.
     *
     * Called once on mount (so users see updates from before they loaded the page),
     * then repeatedly on the POLLING_INTERVAL_MS schedule.
     *
     * Notification Logic:
     *   - If activeContextFiles is populated: Only show the banner if one of the
     *     updated documents matches a file in the user's active context.
     *     This provides a targeted, actionable notification.
     *
     *   - If activeContextFiles is empty (unknown): Show the banner for ANY update.
     *     This is the safe fallback — better to over-notify than miss a critical
     *     document update in an OT environment.
     */
    const checkForUpdates = async () => {
      try {
        // No auth header needed — this endpoint is intentionally open
        const response = await fetch('/api/updates/recent?hours=1');

        if (!response.ok) {
          // Silently fail — don't interrupt the user's workflow for a polling error
          console.warn('[Notifier] Polling endpoint returned non-OK status:', response.status);
          return;
        }

        const data = await response.json();

        if (!data.updates_found) {
          return; // No updates in the last hour — nothing to show
        }

        // Determine whether these updates affect this user's session
        const shouldNotify =
          activeContextFiles.length === 0
            ? true // Fallback: always notify if we can't check context
            : data.documents.some((doc) =>
                activeContextFiles.includes(doc.Original_Filename)
              );

        if (shouldNotify) {
          setRecentUpdates(data.documents);
          setShowBanner(true);
        }

      } catch (error) {
        // Network errors during polling should not throw visible errors to the user
        console.error('[Notifier] Failed to poll for document updates:', error);
      }
    };

    // Run immediately on mount to catch updates that happened before page load
    checkForUpdates();

    // 60-minute polling interval — adjust POLLING_INTERVAL_MS to change frequency.
    // Minimum recommended: 15 minutes. Going lower increases server load without
    // meaningful benefit for this use case.
    const POLLING_INTERVAL_MS = 60 * 60 * 1000; // 1 hour
    const intervalId = setInterval(checkForUpdates, POLLING_INTERVAL_MS);

    // Cleanup: Cancel the interval when the component unmounts to prevent
    // memory leaks and unnecessary API calls after navigation.
    return () => clearInterval(intervalId);

  }, [activeContextFiles]); // Re-run if the context files list changes

  // ---------------------------------------------------------------------------
  // Handlers
  // ---------------------------------------------------------------------------

  /**
   * handleRefresh — Reloads the page to re-initialize the RAG session.
   *
   * A full page reload is the safest way to guarantee the user's session
   * picks up the latest document versions. More sophisticated implementations
   * could trigger a partial context refresh without a full reload.
   */
  const handleRefresh = () => {
    window.location.reload();
  };

  /**
   * handleDismiss — Hides the banner without refreshing.
   *
   * Appropriate when the user has reviewed the updated documents and
   * intentionally chooses to continue working with their current version.
   * The message makes this choice explicit and understandable.
   */
  const handleDismiss = () => {
    setShowBanner(false);
  };

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------

  // Render nothing if there's nothing to notify about
  if (!showBanner || recentUpdates.length === 0) {
    return null;
  }

  return (
    <div
      role="alert"
      aria-live="polite"
      className="bg-amber-50 border-l-4 border-amber-400 px-6 py-4 shadow-sm"
    >
      <div className="flex items-start justify-between max-w-6xl mx-auto">

        {/* Left: Update Details */}
        <div className="flex items-start gap-3">
          <span className="text-amber-500 text-xl mt-0.5" aria-hidden="true">⚠️</span>
          <div>
            <h3 className="text-sm font-bold text-amber-900">
              Document Updates Available
            </h3>
            <p className="text-sm text-amber-800 mt-0.5">
              The following manuals were recently updated. Your current session may be
              using older document versions.
            </p>

            {/* List of updated documents */}
            <ul className="mt-2 space-y-1">
              {recentUpdates.map((doc, idx) => (
                <li key={idx} className="text-sm text-amber-900">
                  <span className="font-medium">
                    {/* Strike through the old version to make the change clear */}
                    <span className="line-through text-amber-600">{doc.Original_Filename}</span>
                    {' → '}
                    <span className="font-bold">{doc.New_Filename}</span>
                  </span>
                  {doc.Update_Timestamp && (
                    <span className="text-amber-600 ml-2 text-xs">
                      (updated {new Date(doc.Update_Timestamp).toLocaleString()})
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </div>

        {/* Right: Action Buttons */}
        <div className="flex flex-col items-end gap-2 ml-6 shrink-0">
          <button
            onClick={handleRefresh}
            className="bg-amber-600 hover:bg-amber-700 text-white text-sm font-bold px-5 py-2 rounded-lg shadow transition-colors whitespace-nowrap"
          >
            Refresh Session
          </button>
          <button
            onClick={handleDismiss}
            className="text-amber-700 hover:text-amber-900 text-xs underline"
          >
            Dismiss · keep current version
          </button>
        </div>

      </div>
    </div>
  );
}
