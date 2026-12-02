<template>
  <div class="wrapper">
    <form class="search-bar" @submit.prevent="runSearch">
      <div class="search-input-wrap">
        <input
          v-model="query"
          class="search-input"
          type="search"
          placeholder="Frage an das Ratsinformationssystem…"
          :disabled="loading"
        />
        <!-- change: sanitize-queries-and-initial-response — clear symbol at
             the end of the input line -->
        <button v-if="query" type="button" class="search-clear"
                aria-label="Eingabe löschen" title="Eingabe löschen"
                @click="clearQuery">✕</button>
      </div>
      <button class="search-btn" type="submit" :disabled="loading || !query.trim()">
        {{ loading ? 'Suche…' : 'Suchen' }}
      </button>
    </form>
    <p v-if="error" class="api-error">{{ error }}</p>
    <!-- change: quoted-phrase-search — teach the phrase syntax where it is used -->
    <p class="phrase-hint">Begriffe in "Anführungszeichen" werden als exakte Begriffe gesucht.</p>
    <!-- change: sanitize-queries-and-initial-response — canned landing view:
         visible but calm, directs to a live search for fresh results -->
    <p v-if="snapshotMode && !error" class="snapshot-hint">
      Gespeicherter Beispielsatz für die Startseite — suchen Sie für aktuelle Ergebnisse.
    </p>
    <!-- change: fix-gremium-session-docs-thread — the D7 chips sheet was a
         bare floating div (chips + hint without card); both chip flows
         (D7 weak-recall chips and clarification chips) now go through the
         styled RelatedHintsCard below -->
    <button v-if="threadTurn >= 2 || threadReset" type="button"
            class="thread-new" :disabled="loading"
            title="Unterhaltung zurücksetzen und neu starten"
            @click="resetThread">Neues Thema ⟲</button>
  </div>

  <div class="wrapper" v-if="rawData || loading">
    <header class="query-header">
      <h2>
        {{ (rawData && rawData.query) || query }}
        <span v-if="loading" class="header-spinner" title="Suche läuft…"></span>
      </h2>
    </header>
    <RouteInfo
      :intent="intent"
      :applied-filters="appliedFilters"
      :gremium="gremium"
      :fallback-notes="fallbackNotes"
    />
    <div v-if="emptyResponse" class="empty-response">
      <p class="empty-title">{{ emptyResponse.message }}</p>
      <p class="empty-detail">
        Versucht: {{ emptyResponse.intent }}<template v-if="scopeText"> · Scope: {{ scopeText }}</template>
      </p>
    </div>
  </div>
  <!-- change: rework-search-result-cards — card order for search_topic:
       summary → related hints (only without topic focus) → map → timeline
       → network graph (moved from the former first position). The
       top-10-files card and the unstyled tags/related-documents paragraph
       are dropped. -->
  <DetailPanel
    :selection="selection"
    :graph="graph"
    :is-mobile="isMobile"
    :expanding="expanding"
    :expandable-types="expandableTypes"
    :snapshot-mode="snapshotMode"
    @close="selection = null"
    @expand="onExpand"
  />
  <div class="wrapper">
    <TopicList
      v-if="topics.length"
      :topics="topics"
      @select="onSelect"
    />
    <SummaryCard v-else-if="summary || summaryLoading" :key="sessionId || 'snapshot'" :summary="summary" :loading="summaryLoading && !summary" :mapAvailable="hasGeo" :files="summaryFiles" :refining="refining" :refined="summaryRefined" :feedback-status="feedbackStatus" @refine="onRefine" @toggle-file="onToggleFile" @feedback="onFeedback" />
    <!-- change: fix-gremium-session-docs-thread — the card is HIDDEN when
         the themensuche delivered at least one file: a real hit list
         leaves no room for "Verfeinerung & verwandte Dokumente"; the card
         is for the nebulous case (no files, weak recall, clarification
         chips). -->
    <RelatedHintsCard v-if="!topicalSummary && !((files && files.length) || (summaryFiles && summaryFiles.length)) && ((kgChips && kgChips.length) || (threadChips && threadChips.length) || (relatedDocs && relatedDocs.length))"
      :chips="kgChips && kgChips.length ? kgChips : (threadChips || [])" :hint="threadHint" :related="relatedDocs || []"
      @pick="kgChips && kgChips.length ? onKgChipPick($event) : applyThreadChip($event)" />
    <!-- change: hide-followup-chips-with-summary — "Mögliche Vertiefungen"
         follows the same rule (user rule, 2026-11-26): with a summary over
         selected files (or a plain hit list) no refinement chips render -->
    <FollowupChips v-if="(followups && followups.length) && !((files && files.length) || (summaryFiles && summaryFiles.length))"
      :questions="followups" :state="stateToken" :sessionId="stateSession" @pick="onFollowupPick" />
  </div>
  <div class="wrapper">
    <!-- change: geo-gating (map scope = selected documents) — the pane and
         the summary's "Karte verfügbar" hint follow the ACTUAL /geo
         content: the graph-stage geo_available flag is a superset
         (agenda/aux links) and no longer decides visibility -->
    <GeoMap v-if="hasGeo" :feature-collection="geoFC" :summary-files="summaryFiles" />
  </div>
  <!-- change: progressive-frontend-rendering — the timeline card fills in
       as its stages arrive; the files card is dropped for search_topic
       (show-files=false) -->
  <div class="wrapper" v-if="answerMode !== 'list_topics' && (rawData || loadingFiles || loadingTimeline)">
    <TimeLine
      :show-files="false"
      :files="files"
      :files-loading="loadingFiles"
      :timeline="timeline"
      :timeline-loading="loadingTimeline"
    />
  </div>
  <div class="wrapper">
    <!-- change: rework-search-result-cards — the network view moved after
         the timeline card; it mounts when the graph stage has delivered -->
    <NetworkView v-if="graph && graph.nodes && graph.nodes.length" :graph="graph"
      :active-file-keys="activeFileKeys"
      :rejected-file-keys="rejectedFileKeys"
      :active-item-keys="activeItemKeys"
      :can-reset="graph !== baseGraph"
      :scope="graphScope" @toggle-scope="onToggleScope"
      @select="onSelect" @reset="onResetGraph" />
    <div v-else-if="loadingGraph" class="pane-loading-card">
      <span class="pane-spinner"></span>
      <span>Netzwerk wird aufgebaut…</span>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted, defineAsyncComponent } from 'vue';
import TimeLine from './TimeLine.vue';
import SummaryCard from './SummaryCard.vue';
import RelatedHintsCard from './RelatedHintsCard.vue';
// change: rework-search-result-cards — the bare RelatedDocsList wrapper was
// dropped from this view; RelatedHintsCard hosts the related documents now
import FollowupChips from './FollowupChips.vue';
import DetailPanel from './DetailPanel.vue';
import RouteInfo from './RouteInfo.vue';
import TopicList from './TopicList.vue';
import { ask as apiAsk, search as apiSearch, summarize as apiSummarize, expand as apiExpand, followup as apiFollowup, geoUrl, timeline as apiTimeline, graph as apiGraph, sendFeedback } from '../api.js';
import { instance } from '../instanceStore.js';
// lazy: keeps echarts (large) out of the main bundle until the graph exists
const NetworkView = defineAsyncComponent(() => import('./NetworkView.vue'));
// lazy: keeps leaflet out until a georeferenced result arrives
const GeoMap = defineAsyncComponent(() => import('./GeoMap.vue'));

// default query from the instance config (falls back to Karlsruhe default)
const DEFAULT_QUERY = instance.defaultQuery;

const query = ref(DEFAULT_QUERY);
const rawData = ref(null);
const summary = ref(null);
const selection = ref(null);
const isMobile = ref(false);
const loading = ref(false);
const expanding = ref(false);
const summaryLoading = ref(false);
const summaryFiles = ref([]);
const refining = ref(false);
const summaryRefined = ref(false);
// per-session exclusions — applied to every subsequent summarize call
const summaryExclude = ref([]);
// summarizer-refused documents (arrives with the /summarize response)
const summaryRefused = ref([]);
const geoAvailable = ref(false);
const geoFC = ref(null);
// the pane + the summary's "Karte verfügbar" hint follow the ACTUAL /geo
// content — the graph-stage geo_available flag is a superset (agenda/aux
// links) and only decides whether fetching /geo is worthwhile
const hasGeo = computed(() => !!(geoFC.value?.features?.length));
const error = ref(null);
const sessionId = ref(null);
// kg-app-integration state: follow-up chips + related docs
const followups = ref(null);
// kg-app-integration D7: query-thread state sent back with each turn
const threadState = ref(null);
const threadSession = ref(null);
const threadTurn = ref(0);
const threadReset = ref(false);
const threadChips = ref([]);   // chips-mode payload (5 tag proposals)
const threadHint = ref(null);
const kgChips = ref(null);
// change: rework-search-result-cards — topic focus above the threshold
// enables a topical summary; the related-hints card is shown ONLY without it
const topicalSummary = ref(false);
// kg-app-integration kg-related cards are unified in `relatedDocs` below

const stateToken = ref(null);
const stateSession = ref(null);
const relatedDocs = ref(null);
// change: intent-router — routing outcome of the last /ask call
const intent = ref(null);
const appliedFilters = ref([]);
const gremium = ref(null);
const fallbackNotes = ref([]);
const emptyResponse = ref(null);
// change: intent-router (D10) — meeting-centric answers: topics replace
// the LLM summary, no map
const topics = ref([]);
const answerMode = ref(null);
// change: sanitize-queries-and-initial-response — the landing view for the
// default query is served from the bundled snapshot (no live session)
const snapshotMode = ref(false);

// change: ai-act-feedback-ui — summary feedback state; the SummaryCard is
// keyed by sessionId so the card-local checkbox resets with every new
// session, and feedbackStatus resets here on every search
const feedbackStatus = ref('idle');

// graph is mutable state: search replaces it, /expand merges into it
const graph = ref(null);
// change: agenda-sibling-documents follow-up — search-time snapshot; the
// network view's reset control restores it after "Nachbarn laden"
// expansions (an organization pulls in ALL its meetings ever)
const baseGraph = ref(null);

// change: progressive-frontend-rendering — per-stage state: the file list
// arrives with the stage-1 response, the timeline with stage 2, the graph
// last; each pane shows its own loading state until then
const files = ref([]);
const timeline = ref([]);
const loadingFiles = ref(false);
const loadingTimeline = ref(false);
const loadingGraph = ref(false);
// monotonically increasing token — responses from a superseded search are
// dropped instead of overwriting the newer search's panes
let searchToken = 0;

// change: network-highlighting — answer-list membership/rejection in the
// network view, derived from the live summary state (updates on every
// toggle/refine without a new search)
const activeFileKeys = computed(() =>
  (summaryFiles.value || [])
    .filter((f) => f.oparlKey && !f.excluded)
    .map((f) => f.oparlKey));
const rejectedFileKeys = computed(() => [...new Set([
  ...summaryExclude.value,
  ...summaryRefused.value,
])]);
const activeItemKeys = computed(() =>
  (topics.value || []).map((t) => t.oparlKey).filter(Boolean));

const onSelect = (sel) => {
  // 3.1: selection opens the detail panel; links (oparlId / PDF) live there
  selection.value = sel;
};

// change: sanitize-queries-and-initial-response — clear the input line
function clearQuery() {
  threadState.value = null;
  threadSession.value = null;
  threadTurn.value = 0;
  threadChips.value = [];
  threadHint.value = null;
  query.value = '';
}

// kg-app-integration: follow-up turn (sealed state token) + cluster chips
async function onFollowupPick(question) {
  if (!stateToken.value || !stateSession.value) return;
  loading.value = true;
  error.value = null;
  try {
    const result = await apiFollowup(question, {
      state: stateToken.value,
      sessionId: stateSession.value,
    });
    if (result.clarification) {
      kgChips.value = result.clarification.options
        .map((o) => ({ topic: o.topic, example: o.example, question: o.topic,
                      state: result.state, sessionId: result.state_session }));
    } else if (result.followups) {
      followups.value = result.followups;
      stateToken.value = result.state;
      stateSession.value = result.state_session || result.sessionId;
    }
    _consumeThreadState(result);
    // change: ai-act-feedback-ui — the followup response refreshes the
    // opaque state pair like any other response (see _consumeState)
    _consumeState(result);
    if (result.related_documents) relatedDocs.value = result.related_documents;
    if (result.summary) {
      summary.value = result.summary;
      summaryLoading.value = false;
      loading.value = false;
    }
  } catch (e) {
    error.value = `Follow-up fehlgeschlagen (${e.message})`;
    loading.value = false;
  }
}
async function onKgChipPick(chipOrTopic) {
  // change: fix-gremium-session-docs-thread — chip picks are transmitted
  // as OPTION SELECTIONS (structured `option` field), not as text input:
  // the backend offered the option, so routing treats the request as a
  // deterministic follow-up on the sealed thread. The query field shows
  // the selected topic for transparency only.
  const chip = (chipOrTopic && typeof chipOrTopic === 'object') ? chipOrTopic : null;
  const topic = chipOrTopic && chipOrTopic.topic ? chipOrTopic.topic
    : (typeof chipOrTopic === 'string' ? chipOrTopic : null);
  if (!topic) return;
  query.value = topic;
  await runSearch({ option: { topic, example: chip?.example || null,
                              facet: chip?.facet || null } });
}
// kg-app-integration D7: thread plumbing -------------------------------------------------
// change: ai-act-feedback-ui — the state pair is OPAQUE to the frontend:
// store whatever the current response provides, return it verbatim with
// feedback. Sealing/validating/decoding is backend policy (session-bound
// seal; no database); the frontend never opens it.
function _consumeState(result) {
  stateToken.value = result.state ?? null;
  stateSession.value = result.state_session || result.sessionId || null;
}
function _threadPayload() {
  // change: fix-gremium-session-docs-thread — follow-up vs fresh topic is
  // decided by INTENT ROUTING on the server (classify_thread_turn) for
  // every request; the UI always carries the sealed thread state when one
  // exists. `{fresh:true}` only when the UI genuinely has none (app load,
  // after "Neues Thema ⟲", first request of a tab).
  if (threadState.value && threadSession.value) {
    return { state: threadState.value, session_id: threadSession.value };
  }
  return { fresh: true };
}
function _consumeThreadState(result) {
  threadState.value = result.state || null;
  threadSession.value = result.state_session || null;
  threadTurn.value = (result.thread && result.thread.turn_count) || 0;
  threadReset.value = !!result.thread_reset;
  if (result.mode === 'chips') {
    threadChips.value = (result.chips || []).map(c => ({
      topic: c.topic, example: c.example || '', question: c.topic,
    }));
    threadHint.value = result.hint || null;
  } else {
    threadChips.value = [];
    threadHint.value = null;
  }
  // change: request-thread-facets — SLOT-FILLING options: backend-offered
  // options (facet kind, e.g. gremium bodies) render via the same options
  // card; the selection travels as an `option` (structured slot fill).
  if (result.mode === 'options' && (result.options && result.options.entries)) {
    kgChips.value = (result.options.entries || []).map(o => ({
      topic: o.topic, example: o.example || '',
      facet: result.options.facet || null,
    }));
    threadHint.value = result.options.hint
      || (result.options.facet === 'gremium' ? 'Welches Gremium?' : null);
  } else if (result.mode === 'options') {
    kgChips.value = [];
  }
}
async function applyThreadChip(chip) {
  // change: fix-gremium-session-docs-thread — D7 chips are backend
  // options too: transmitted as option selection
  query.value = chip.topic || '';
  threadChips.value = [];
  threadHint.value = null;
  await runSearch({ option: { topic: chip.topic, example: chip.example || null } });
}
async function resetThread() {
  threadState.value = null;
  threadSession.value = null;
  threadTurn.value = 0;
  threadReset.value = false;
  threadChips.value = [];
  threadHint.value = null;
}

async function runSearch({ option = null } = {}) {
  // change: fix-gremium-session-docs-thread — follow-up vs fresh is
  // decided by intent routing server-side (classify_thread_turn) with the
  // thread state carried on every request; options are OPTIONAL (only
  // chip picks transmit one).
  const q = query.value.trim();
  if (!q || loading.value) return;
  // change: sanitize-queries-and-initial-response — "Suchen" always runs
  // the LIVE pipeline (the snapshot is only the initial landing view);
  // this also makes the button respond for an unchanged input field
  const token = ++searchToken;
  loading.value = true;
  error.value = null;
  // clear all panes immediately — no stale data while the new search runs
  rawData.value = null;
  graph.value = null;
  baseGraph.value = null;
  graphScope.value = 'documents';  // change: disable-organisation-expansion — default scope per search
  files.value = [];
  timeline.value = [];
  loadingFiles.value = true;
  loadingTimeline.value = true;
  loadingGraph.value = true;
  summary.value = null;
  summaryLoading.value = false;
  summaryFiles.value = [];
  topicalSummary.value = false;
  refining.value = false;
  summaryRefined.value = false;
  summaryExclude.value = [];
  summaryRefused.value = [];
  geoAvailable.value = false;
  geoFC.value = null;
  selection.value = null;
  // change: fix-gremium-session-docs-thread — chip/related cards are
  // cleared with the panes: stale chips from the previous topic otherwise
  // linger below a newer view (user finding: dangling chips under the
  // gremium topic card). Rule: chips are ALWAYS inside a card.
  followups.value = null;
  kgChips.value = null;
  relatedDocs.value = null;
  threadChips.value = [];
  threadHint.value = null;
  // Thread state is NOT touched here — intent routing decides
  // follow-up vs a fresh topic; only response consumption
  // (_consumeThreadState / user's "Neues Thema") clears history
  intent.value = null;
  appliedFilters.value = [];
  gremium.value = null;
  fallbackNotes.value = [];
  emptyResponse.value = null;
  topics.value = [];
  answerMode.value = null;
  snapshotMode.value = false;
  feedbackStatus.value = 'idle';  // change: ai-act-feedback-ui
  try {
    // stage 1: /ask routes the query (intent + filters) and runs recall —
    // the file list renders as soon as this returns, timeline and graph
    // follow via the staged endpoints (change: progressive-frontend-
    // rendering)
    const result = await apiAsk(q, { sessionId: sessionId.value, topK: 10, summarize: false,
                                     thread: _threadPayload(), option });
    // change: request-thread-facets — slot-filling OPTIONS: render the
    // backend-offered options in the related-hints card and skip the
    // staged follow-ups (no run until a selection is made)
    if (result.mode === 'options' && result.options && result.options.entries) {
      _consumeThreadState(result);
      if (token !== searchToken) return;
      kgChips.value = (result.options.entries || []).map(o => ({
        topic: o.topic, example: o.example || '',
        facet: result.options.facet || null,
      }));
      threadHint.value = result.options.hint || '';
      loadingFiles.value = false; loadingTimeline.value = false; loadingGraph.value = false;
      loading.value = false;
      rawData.value = { query: result.query || query.value };
      intent.value = result.intent || null;
      return;
    }
    if (result.clarification || result.followups) {
      // clarification chips (kg-app-integration D4b) vs followup questions —
      // both carry the opaque state pair (kg-app-integration D7)
      followups.value = result.followups;
      _consumeState(result);
    }
    if (result.related_documents) relatedDocs.value = result.related_documents;
    // change: ai-act-feedback-ui — the latest response's opaque state pair
    // is what feedback returns (see _consumeState)
    _consumeState(result);
    // change: fix-followup-deixis — HYDRATE the thread state after every
    // stage-1 /ask: the followup decision rides the sealed state; without
    // this the second request sends {fresh:true} and the routing never
    // sees the history ("thread follow-up found nothing in the browser")
    _consumeThreadState(result);
    if (result.clarification && result.clarification.options) {
      kgChips.value = result.clarification.options.map(o => ({
        topic: o.topic, example: o.example || "", question: o.topic, state: null, sessionId: null,
      }));
    }
    
    if (token !== searchToken) return;  // superseded by a newer search
    applyStage1(result);
    loadingFiles.value = false;  // stage-1 delivered the file list
    // design D10: meeting-centric answers show the topic list instead of
    // the LLM summary — skip the async summarize round-trip entirely
    if (result.sessionId && answerMode.value !== 'list_topics') {
      summaryLoading.value = true;
      apiSummarize(result.sessionId)
        .then((res) => {
          if (token !== searchToken) return;
          if (res.summary) summary.value = res.summary;
          summaryFiles.value = res.files || [];
          summaryRefined.value = !!res.refined;
          summaryExclude.value = (res.files || []).filter(f => f.excluded).map(f => f.oparlKey);
          summaryRefused.value = res.refused || summaryRefused.value;
          // the summary narrows the map scope to the selected documents —
          // always refresh (unconditional: geoAvailable may still be unset
          // when the summary wins the race against the graph response)
          fetchGeo(token);
        })
        .catch(() => {
          // summary is optional — but the map scope decision (fallback vs
          // summary) must still be made once the outcome is known
          if (geoAvailable.value) fetchGeo(token);
        })
        .finally(() => { summaryLoading.value = false; });
    }
    loading.value = false;
    // stage 2: timeline. change: fix-gremium-session-docs-thread (task
    // 7.4) — a gremium session view (list_topics) shows ONLY the topic
    // list: no timeline fetch, no graph fetch (and thus no map/related
    // cards beyond this view)
    if (answerMode.value === 'list_topics') {
      loadingTimeline.value = false;
      loadingGraph.value = false;
      graph.value = null;
    } else {
      fetchTimeline(result.sessionId, token);
    }
    // stage 3: graph (also carries geo availability — the map is fetched
    // after the graph, its scope is the graph-connected answer set)
    fetchGraph(result.sessionId, token);
  } catch (e) {
    error.value = `Suche fehlgeschlagen (${e.message}). Läuft der API-Server? (uvicorn src.apiServer:app --port 8000)`;
    loading.value = false;
    loadingFiles.value = false;
    loadingTimeline.value = false;
    loadingGraph.value = false;
  }
}

// change: progressive-frontend-rendering — stage 2/3 follow-ups. A failed
// stage logs a warning and clears only its own loading flag, so no pane is
// stuck spinning.
async function fetchTimeline(sid, token) {
  try {
    const res = await apiTimeline(sid);
    if (token !== searchToken) return;
    timeline.value = res.timeline || [];
  } catch (e) {
    console.warn(`Zeitachse konnte nicht geladen werden (${e.message})`);
  } finally {
    if (token === searchToken) loadingTimeline.value = false;
  }
}

// change: disable-organisation-expansion — graph scope state: the default
// view shows only the nodes related to the top_k answer documents; the
// toggle switches to the full result-list traversal. Both are computed
// once per session server-side, switching just re-serves.
const graphScope = ref('documents');
const expandableTypes = ref([]);

async function fetchGraph(sid, token, scope = graphScope.value) {
  try {
    const res = await apiGraph(sid, scope);
    if (token !== searchToken) return;
    applyGraph(res);
  } catch (e) {
    console.warn(`Netzwerk konnte nicht geladen werden (${e.message})`);
    if (token === searchToken) loadingGraph.value = false;
  }
}

async function onToggleScope() {
  if (!sessionId.value) return;
  const next = graphScope.value === 'documents' ? 'full' : 'documents';
  loadingGraph.value = graph.value === null;
  graphScope.value = next;
  await fetchGraph(sessionId.value, searchToken, next);
}

// change: summary-refine-file-control — user actions re-run the summarizer
// with full content; the current summary stays visible until the new one
// replaces it
// change: summary-refine-file-control — user actions re-run the summarizer
// with full content; the current summary stays visible until the new one
// replaces it. The exclusion set sent here is authoritative (replace
// semantics server-side), so one run per click is enough — unless a toggle
// happens while a refine is in flight: the request would carry a stale
// set (lost update), so a set change is re-sent after the in-flight run.
let lastSentExclude = null;
let resummarizeQueued = false;
let queuedExclude = null;
async function runSummarize({ refine = false, exclude = [] } = {}) {
  if (!sessionId.value) return;
  if (refining.value) {
    // a run is in flight — remember that the exclusion set changed under
    // it and re-send the CURRENT set when the run finishes
    if (JSON.stringify(exclude) !== JSON.stringify(lastSentExclude)) {
      resummarizeQueued = true;
      queuedExclude = [...exclude];
    }
    return;
  }
  refining.value = true;
  lastSentExclude = [...exclude];
  try {
    const res = await apiSummarize(sessionId.value, { refine, exclude });
    if (res.in_progress) {
      // another refine owns the session — but the exclusion set was
      // already updated server-side, so the map must still catch up
      if (geoAvailable.value) fetchGeo();
      return;
    }
    if (res.summary) summary.value = res.summary;
    if (resummarizeQueued) {
      // a toggle happened while this refine ran: the user's newer local
      // state stays authoritative — do not let the (stale) response
      // revert it; the queued re-send below applies it server-side
      summaryFiles.value = (res.files || []).map(f => ({
        ...f, excluded: summaryExclude.value.includes(f.oparlKey),
      }));
    } else {
      summaryFiles.value = res.files || [];
      summaryExclude.value = (res.files || []).filter(f => f.excluded).map(f => f.oparlKey);
    }
    summaryRefined.value = !!res.refined;
    summaryRefused.value = res.refused || summaryRefused.value;
    if (geoAvailable.value) fetchGeo();
  } catch (e) {
    // the exclusion set was already recorded server-side (request-time),
    // so the map must refetch even when the refine itself failed —
    // otherwise deselected documents linger on the map
    if (geoAvailable.value) fetchGeo();
  } finally {
    refining.value = false;
    if (resummarizeQueued && sessionId.value) {
      resummarizeQueued = false;
      const exclude = queuedExclude || summaryExclude.value;
      queuedExclude = null;
      runSummarize({ refine: true, exclude });
    }
  }
}

const onRefine = () => {
  // change: sanitize-queries-and-initial-response — in snapshot mode the
  // refine click upgrades to a LIVE run of the current query (the snapshot
  // has no session to refine); afterwards the button refines for real
  if (snapshotMode.value) {
    snapshotMode.value = false;
    runSearch();
    return;
  }
  runSummarize({ refine: true, exclude: summaryExclude.value });
};

// change: intent-router — human-readable tried-scope for the empty state
const scopeText = computed(() => {
  const parts = [];
  if (gremium.value?.orgs?.length) parts.push(gremium.value.orgs.join(', '));
  for (const f of appliedFilters.value) {
    if (f.facet === 'tag' && f.values?.length) parts.push(`Typ ${f.values.join('/')}`);
    if (f.facet === 'organization' && !gremium.value?.orgs?.length && f.values?.length)
      parts.push(f.values.join(', '));
  }
  return parts.join(', ');
});

const onToggleFile = ({ oparlKey, excluded }) => {
  if (snapshotMode.value) return;  // snapshot: no live session to re-run
  const current = new Set(summaryExclude.value);
  if (excluded) current.add(oparlKey); else current.delete(oparlKey);
  summaryExclude.value = [...current];
  // immediate verdict feedback — the label must not wait for the slow
  // full-content re-run (user finding: label out of sync with the toggle)
  summaryFiles.value = summaryFiles.value.map(f =>
    f.oparlKey === oparlKey ? { ...f, excluded } : f);
  runSummarize({ refine: true, exclude: summaryExclude.value });
};

// change: ai-act-feedback-ui — forward the verdict, the privacy checkbox
// flag, the displayed summary text and the conversation's opaque state
// pair (see _consumeState) to the API. Strictly best-effort: a failure
// surfaces only as a hint in the card footer, never as a page error. A
// failed send stays retryable (only 'sending'/'sent' block a re-click).
// The offline snapshot has no state pair — the request then carries
// nulls (entry thread: null). Feedback is accepted once per SUMMARY
// VERSION: every refine produces a fresh summary and re-enables the
// buttons (initial and refined feedback are not distinguished in the
// log — the timestamp separates them).
async function onFeedback({ verdict, privacy }) {
  if (feedbackStatus.value === 'sending' || feedbackStatus.value === 'sent') return;
  feedbackStatus.value = 'sending';
  try {
    await sendFeedback(verdict, {
      privacy,
      summary: summary.value,
      state: stateToken.value,
      sessionId: stateSession.value || sessionId.value,
    });
    feedbackStatus.value = 'sent';
  } catch {
    feedbackStatus.value = 'error';
  }
}

// change: ai-act-feedback-ui — a changed summary (initial → refined →
// refined with different document set) is a fresh feedback opportunity
watch(summary, () => {
  if (feedbackStatus.value !== 'idle') feedbackStatus.value = 'idle';
});

// change: progressive-frontend-rendering — stage-1 applier: intent fields,
// facets, file list. Timeline and graph fill in later (applyTimeline /
// applyGraph); geo availability only becomes known with the graph stage.
function applyStage1(result) {
  rawData.value = result;
  summary.value = result.summary || null;
  // change: rework-search-result-cards — topical flag decides whether the
  // related-hints card (chips + related docs) is rendered
  topicalSummary.value = !!result.topical_summary;
  files.value = result.top_files || [];
  sessionId.value = result.sessionId || sessionId.value;
  // change: intent-router — routing fields (absent on plain /search)
  intent.value = result.intent || null;
  appliedFilters.value = result.applied_filters || [];
  gremium.value = result.gremium || null;
  fallbackNotes.value = result.fallback_notes || [];
  emptyResponse.value = result.empty_response || null;
  // change: intent-router (D10) — meeting-centric answers
  topics.value = result.topics || [];
  answerMode.value = result.answer_mode || null;
  summaryRefused.value = (result.summary_refused || []).map(r => r.oparlKey).filter(Boolean);
  geoFC.value = null;
  selection.value = null;
  // meeting-mode answers precompute their graph server-side — it arrives
  // with the staged /graph call like any other session
}

// stage-3 applier: graph + geo availability
function applyGraph(res) {
  graph.value = res.graph || { nodes: [], edges: [] };
  baseGraph.value = graph.value;  // reset anchor (onExpand replaces, not mutates)
  loadingGraph.value = false;
  // change: disable-organisation-expansion — expandability is derived from
  // the payload (single source of truth, no per-type frontend list)
  expandableTypes.value = res.expandable_types || expandableTypes.value;
  geoAvailable.value = !!res.geo_available && !!sessionId.value;
  // the summary usually arrives after the graph — its .then fetches /geo
  // with the summary-scope (selected documents only). Fetching here too
  // would race: whichever response resolves last wins, and the stale
  // pre-summary payload (agenda-item/aux-file POIs) could overwrite the
  // corrected one (user finding: Rintheim polygon without a document, not
  // going away on deselect). Only fetch when the summary is already done.
  if (geoAvailable.value && !summaryLoading.value) fetchGeo();
}

// 2.2: merge /expand response into the current graph, by node id —
// existing nodes/edges are kept (and keep their layout), only new ones append
async function onExpand(nodeId) {
  // snapshot mode: no live session behind the nodes — the control is
  // disabled; this guard covers programmatic calls
  if (expanding.value || snapshotMode.value) return;
  expanding.value = true;
  error.value = null;
  try {
    const partial = await apiExpand(nodeId);
    const g = graph.value || { nodes: [], edges: [] };
    const nodeIds = new Set(g.nodes.map((n) => n.id));
    const edgeKeys = new Set(g.edges.map((e) => `${e.source}|${e.relation}|${e.target}`));
    const newNodes = partial.nodes.filter((n) => !nodeIds.has(n.id));
    const newEdges = partial.edges.filter((e) => !edgeKeys.has(`${e.source}|${e.relation}|${e.target}`));
    graph.value = {
      nodes: [...g.nodes, ...newNodes],
      edges: [...g.edges, ...newEdges],
    };
  } catch (e) {
    error.value = `Erweiterung fehlgeschlagen (${e.message})`;
  } finally {
    expanding.value = false;
  }
}

// change: agenda-sibling-documents follow-up — restore the search-time
// graph after "Nachbarn laden" expansions
function onResetGraph() {
  if (!baseGraph.value) return;
  graph.value = baseGraph.value;
  selection.value = null;
}

// fetch the map FeatureCollection; re-fetched when the summary verdict
// arrives (the scope narrows to the selected documents) and after every
// toggle/refine. Two guards prevent stale payloads from winning:
// - the search token (a newer search invalidates in-flight fetches)
// - a per-search sequence number: the LAST ISSUED fetch wins, even when
//   an earlier fetch resolves later (user finding: the pre-summary
//   graph-scope payload overwrote the summary-scope one)
let geoFetchSeq = 0;
async function fetchGeo(token = searchToken) {
  // snapshot mode has no session — the FeatureCollection comes from the
  // snapshot file (change: sanitize-queries-and-initial-response)
  if (snapshotMode.value || !sessionId.value) return;
  const seq = ++geoFetchSeq;
  try {
    const res = await fetch(geoUrl(sessionId.value));
    if (!res.ok) return;
    const fc = await res.json();
    // assign even when EMPTY: an empty FeatureCollection is a real state
    // (the last geo-bearing document was deselected) — keeping the previous
    // payload here left deselected POIs on the map (user finding)
    if (token === searchToken && seq === geoFetchSeq) geoFC.value = fc;
  } catch { /* map is optional */ }
}

// change: sanitize-queries-and-initial-response — the snapshot carries all
// staged payloads at once (captured live for the default query by
// scripts/capture_initial_response.py). Used directly for the landing
// view (offline=false: no error banner, subtle hint instead) and as the
// offline fallback when the API is unreachable (offline=true: banner).
async function applySnapshot(offline) {
  try {
    const data = (await import('../assets/sampleData.json')).default;
    const result = data;
    sessionId.value = null;  // snapshot mode has no live session
    applyStage1(result);
    loadingFiles.value = false;
    timeline.value = result.timeline || [];
    loadingTimeline.value = false;
    applyGraph({
      graph: result.graph,
      geo_available: result.geo_available,
      expandable_types: result.expandable_types,
    });
    // per-file metadata for the interactive list: the snapshot is capture
    // time's verdict (refused docs start excluded, as after a live run)
    summaryFiles.value = (result.top_files || []).map(f => ({
      oparlKey: f.oparlKey, name: f.name, fileName: f.fileName,
      downloadUrl: f.downloadurl || f.oparlId,
      refused: (result.summary_refused || []).some(r => r.oparlKey === f.oparlKey),
      excluded: (result.summary_refused || []).some(r => r.oparlKey === f.oparlKey),
    }));
    geoFC.value = result.geo || null;
    snapshotMode.value = true;
    error.value = offline ? 'API nicht erreichbar — zeige gespeicherten Beispielsatz.' : null;
  } catch (e) {
    error.value = 'Weder API noch Beispieldaten verfügbar.';
    loadingFiles.value = false;
    loadingTimeline.value = false;
    loadingGraph.value = false;
  }
}

async function loadSampleFallback() {
  await applySnapshot(true);
}

const checkMobile = () => {
  isMobile.value = window.innerWidth <= 768;
};

onMounted(async () => {
  checkMobile();
  window.addEventListener('resize', checkMobile);
  // change: sanitize-queries-and-initial-response — the landing view is
  // served from the bundled snapshot WITHOUT any API call; a live run
  // happens only on user action ("Suchen"/"Verfeinern")
  await applySnapshot(false);
});

onUnmounted(() => {
  window.removeEventListener('resize', checkMobile);
});
</script>

<style>
/* kg-app-integration D7: thread chips sheet + reset */
.thread-new { margin: .4rem .5rem 0 0; border: none; background: none; color: var(--muted, #889);
  cursor: pointer; font-size: .8rem; padding: .25rem .5rem; }
.thread-new:hover { color: var(--fg, inherit); text-decoration: underline; }

* {
  box-sizing: border-box;
}

.wrapper {
  max-width: 1200px;
  margin: 0 auto;
  padding: 20px;
  font-family: system-ui, -apple-system, sans-serif;
}

.search-bar {
  display: flex;
  gap: 10px;
}

.search-input-wrap {
  position: relative;
  flex: 1;
  display: flex;
}

.search-input {
  flex: 1;
  padding: 12px 36px 12px 16px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  font-size: 1rem;
  font-family: inherit;
}

/* change: sanitize-queries-and-initial-response — clear symbol */
.search-clear {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  border: none;
  background: none;
  color: #6b7280;
  font-size: 0.95rem;
  cursor: pointer;
  padding: 4px;
  line-height: 1;
}
.search-clear:hover { color: #1f2937; }

.search-input:focus {
  outline: none;
  border-color: #667eea;
}

.search-btn {
  background: #667eea;
  color: white;
  border: none;
  padding: 12px 24px;
  border-radius: 8px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}

.search-btn:disabled {
  background: #c7d2fe;
}

.api-error {
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 0.88rem;
}

/* change: sanitize-queries-and-initial-response — canned landing hint */
.snapshot-hint {
  color: #6b7280;
  font-size: 0.82rem;
  margin: 6px 2px 0;
}

/* change: quoted-phrase-search — phrase syntax hint */
.phrase-hint {
  color: #6b7280;
  font-size: 0.8rem;
  margin: 6px 2px 0;
}

/* Query header (moved from TimeLine.vue — sits above all result panes) */
.query-header {
  margin-bottom: 0;
  padding: 16px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border-radius: 8px;
  color: white;
  box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
}

.query-header h2 {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 600;
  word-break: break-word;
  display: flex;
  align-items: center;
  gap: 12px;
}

.header-spinner {
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  border: 3px solid rgba(255, 255, 255, 0.35);
  border-top-color: white;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

/* change: progressive-frontend-rendering — loading card for the network
   view while the graph stage is pending */
.pane-loading-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 32px 24px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
  color: #6b7280;
  font-size: 0.9rem;
}

.pane-loading-card .pane-spinner {
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  border: 3px solid #e5e7eb;
  border-top-color: #667eea;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

/* change: intent-router — honest empty state */
.empty-response {
  margin-top: 12px;
  padding: 14px 16px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
}

.empty-title {
  margin: 0;
  font-weight: 600;
  color: #92400e;
}

.empty-detail {
  margin: 4px 0 0;
  font-size: 0.85rem;
  color: #b45309;
}

@media (max-width: 768px) {
  .query-header h2 {
    font-size: 1rem;
  }
}

/* Mobile Responsive */
@media (max-width: 768px) {
  .wrapper {
    padding: 12px;
  }
  .search-bar {
    flex-direction: column;
  }
}
</style>
