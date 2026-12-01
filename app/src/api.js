// RISKI API client (change: api-search-expand, task 2.1)
// The API is addressed same-origin under /api/... — in production the web
// server maps $HOMEURL/api/... to the FastAPI service; in dev the vite
// proxy (vite.config.js) forwards /api/... to localhost:8000. Override
// with VITE_API_BASE for a direct API host if ever needed.
const API_BASE = import.meta.env?.VITE_API_BASE || '/api';

async function post(path, body) {
	const res = await fetch(`${API_BASE}${path}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(body),
	});
	if (!res.ok) {
		let detail = res.statusText;
		try {
			const err = await res.json();
			if (err.detail) detail = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
		} catch { /* non-json error body */ }
		throw new Error(`${path} failed: ${detail}`);
	}
	return res.json();
}

export async function search(query, { topK = 10, filters, signals, summarize = false, thread } = {}) {
	return post('/search', { query, top_k: topK, filters, signals, summarize, thread });
}

// change: intent-router — routed question answering; same result contract
// as /search plus intent/slots/applied_filters/fallback_notes
// change: fix-gremium-session-docs-thread — `option` transmits a chip
// selection as structured data ({topic, example?}); intent routing treats
// it as a deterministic follow-up (the backend offered the option). `query`
// stays the raw user input text (may pair with option for the round trip).
export async function ask(query, { sessionId, topK = 10, signals, summarize = false, thread, option } = {}) {
	return post('/ask', { query, session_id: sessionId, top_k: topK, signals, summarize, thread, option });
}

export async function summarize(sessionId, { refine = false, exclude = [] } = {}) {
	// change: summary-refine-file-control — refine re-runs the summarizer
	// with full content; exclude changes the session's document set
	return post('/summarize', { session_id: sessionId, refine, exclude });
}

// change: progressive-frontend-rendering — staged follow-ups: /timeline is
// stage 2 (traversal + grouped timeline), /graph stage 3 (graph + geo
// availability) of the session started by /ask or /search
export async function timeline(sessionId) {
	return post('/timeline', { session_id: sessionId });
}

// change: disable-organisation-expansion — scope selects the graph view:
// "documents" (default; top_k answer documents only) or "full" (complete
// result-list traversal). Both are computed once per session server-side.
export async function graph(sessionId, scope = 'documents') {
	return post('/graph', { session_id: sessionId, scope });
}

export async function expand(nodeId, limitPerRelation = 25) {
	return post('/expand', { node_id: nodeId, limit_per_relation: limitPerRelation });
}

export async function facets() {
	const res = await fetch(`${API_BASE}/facets`);
	if (!res.ok) throw new Error(`/facets failed: ${res.statusText}`);
	return res.json();
}

export function geoUrl(sessionId) {
	return `${API_BASE}/geo/${sessionId}`;
}

// change: instance-agnostic-config — deployment instance settings
// (branding, map center, legal links); null when unreachable
export async function getInstance() {
	try {
		const res = await fetch(`${API_BASE}/instance`);
		if (!res.ok) return null;
		return await res.json();
	} catch {
		return null;
	}
}

// change: fix-gremium-session-docs-thread — this used a stale duplicate
// (`base`/`jsonHeaders`, undefined → "Follow-up fehlgeschlagen
// (base is not defined)"); it now routes through the shared `post()`
export async function followup(question, { state, sessionId, topK = 10 } = {}) {
  return post('/followup', {
    question,
    state,
    session_id: sessionId,
    top_k: topK,
  });
}

// change: ai-act-feedback-ui — one-click summary feedback. `state` /
// `sessionId` are the OPAQUE state pair the backend provided with the
// current conversation — stored and returned verbatim, never interpreted
// by the frontend (session-bound seal, no database). `summary` is the
// last summarizer output as displayed (logged verbatim). `privacy` is
// the checkbox flag: potential privacy risk or incorrect citation.
export async function sendFeedback(verdict, { privacy = false, summary = null, state = null, sessionId = null } = {}) {
  return post('/feedback', { verdict, privacy, summary, state, session_id: sessionId });
}
