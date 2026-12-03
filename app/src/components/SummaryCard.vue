<template>
	<section class="summary-card">
		<header class="summary-header">
			<h2>
				Zusammenfassung.
				<!-- change: ai-act-feedback-ui — EU icon marking (Art. 50(4)) -->
				<img class="ai-mark" :src="AI_MODIFIED_URL" alt="KI-modifiziert"
					 title="KI-modifiziert — EU-Kennzeichnung nach Art. 50 KI-VO" />
				<span class="disclaimer">{{ instance.aiDisclaimer }}</span>
				<span v-if="loading" class="loading-note">
					<span class="header-spinner"></span> Zusammenfassung wird erstellt…
				</span>
				<span v-else-if="refining" class="loading-note">
					<span class="header-spinner"></span> Verfeinere Zusammenfassung (Volltext)…
				</span>
				<span v-else-if="mapAvailable" class="loading-note map-note" title="Zu den Suchergebnissen gehört eine Karte — weiter unten auf der Seite">
					📍 Karte verfügbar — weiter unten
				</span>
			</h2>
			<div class="header-actions">
				<button v-if="!loading && summary" type="button" class="refine-btn"
						:disabled="refining || refined"
						@click="$emit('refine')"
						:title="refined
							? 'Volltext-Zusammenfassung aktiv — Dokumente ein-/ausschließen für Änderungen'
							: 'Zusammenfassung mit dem Volltext der Dokumente neu erstellen (dauert etwas länger)'">
					{{ refining ? 'Verfeinere…' : 'Verfeinern' }}
				</button>
				<button v-if="!loading && summary" type="button" class="pdf-btn" @click="downloadPdf" title="Zusammenfassung drucken oder als PDF speichern">
					Als PDF speichern
				</button>
			</div>
		</header>

		<div v-if="!loading" class="summary-body" v-html="renderedSummary"></div>

		<!-- change: rework-search-result-cards — the kg chips + related
		     documents moved to RelatedHintsCard.vue -->

		<div v-if="!loading && files.length" class="file-list">
			<ul class="file-items">
				<li v-for="f in files" :key="f.oparlKey" :class="{ excluded: f.excluded }">
					<div v-if="f.via" class="via-label">{{ f.via }}</div>
					<label class="file-item">
						<input type="checkbox" :checked="!f.excluded"
							   :disabled="refining"
							   @change="$emit('toggle-file', { oparlKey: f.oparlKey, excluded: !$event.target.checked })" />
						<span v-if="f.index" class="file-num">Datei {{ f.index }}</span>
						<a v-if="f.downloadUrl" :href="f.downloadUrl" target="_blank" rel="noopener" class="file-name">{{ f.name }}</a>
						<span v-else class="file-name">{{ f.name }}</span>
					</label>
					<!-- change: kg-grounding-priority — "Fakten" control only
					     where response-stage grounding exists -->
					<FactsPopover v-if="f.grounding" :grounding="f.grounding" />
				</li>
			</ul>
		</div>

		<!-- change: ai-act-feedback-ui — card footer: AI GENERATED marking +
		     feedback strip (rendered for every summary; the offline snapshot
		     sends no sealed history) -->
		<footer v-if="!loading && summaryText" class="summary-footer">
			<div class="footer-mark">
				<img class="ai-mark" :src="AI_GENERATED_URL" alt="KI-generiert"
					 title="KI-generiert — EU-Kennzeichnung nach Art. 50 KI-VO" />
			</div>
			<div class="feedback-row">
				<span class="fb-label">Diese Zusammenfassung:</span>
				<button type="button" class="fb-btn" :disabled="feedbackBusy"
						@click="$emit('feedback', { verdict: 'good', privacy: privacyFlag })">Gut</button>
				<button type="button" class="fb-btn fb-btn-bad" :disabled="feedbackBusy"
						@click="$emit('feedback', { verdict: 'bad', privacy: privacyFlag })">Schlecht</button>
				<label class="fb-privacy"
					   title="Ankreuzen, wenn in der Zusammenfassung ein mögliches Datenschutzrisiko oder eine falsche Zitat-/Quellenangabe auffällt">
					<input type="checkbox" v-model="privacyFlag" />
					Privacy <span class="fb-warn" aria-hidden="true">!</span>
				</label>
			</div>
			<p class="fb-explain">
				Das Privacy-Häkchen ankreuzen, wenn hier ein mögliches Datenschutzrisiko
				oder eine falsche Zitat-/Quellenangabe vorliegt. Ein Klick auf
				„Gut“/„Schlecht“ übermittelt die Bewertung — zusammen mit dem Häkchen
				und dem bisherigen Suchverlauf — an den Server.
			</p>
			<p v-if="feedbackStatus === 'sent'" class="fb-ack">Danke — Ihr Feedback wurde gespeichert.</p>
			<p v-else-if="feedbackStatus === 'error'" class="fb-error">Feedback konnte nicht gesendet werden — bitte erneut versuchen.</p>
		</footer>
	</section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import MarkdownIt from 'markdown-it';
import { instance } from '../instanceStore.js';
// change: kg-grounding-priority — per-file "Fakten" popover
import FactsPopover from './FactsPopover.vue';

const props = defineProps({
	summary: {
		type: [String, Array, Object],
		default: ''
	},
	loading: {
		type: Boolean,
		default: false
	},
	mapAvailable: {
		type: Boolean,
		default: false
	},
	// structured per-file metadata from /summarize (change: summary-refine-file-control)
	files: {
		type: Array,
		default: () => []
	},
	refining: {
		type: Boolean,
		default: false
	},
	// full-content mode reached — refine button disabled (toggles still re-run)
	refined: {
		type: Boolean,
		default: false
	},
	// idle | sending | sent | error — owned by the work page (API call site)
	feedbackStatus: {
		type: String,
		default: 'idle'
	}
});

const emit = defineEmits(['refine', 'toggle-file', 'feedback']);

// change: ai-act-feedback-ui — official EU labelling icons (public assets).
// Space-free asset names: the spaced originals broke on a deployment whose
// serving layer did not decode %20 (db-ingest-gate session, 2026-12-03);
// the spaced originals remain for compatibility with older bundles.
// Header: content is AI-reworked from council documents; footer: the
// summary text itself is machine-written.
const AI_MODIFIED_URL = '/icons/ai-act/LABEL_AI_MODIFIED_black_transparent.svg';
const AI_GENERATED_URL = '/icons/ai-act/LABEL_AI_GENERATED_black_transparent.svg';

const privacyFlag = ref(false);
const feedbackBusy = computed(() =>
	props.feedbackStatus === 'sending' || props.feedbackStatus === 'sent');

// change: ai-act-feedback-ui — every summary version (initial, refine,
// refine after document toggles) is its own feedback opportunity: a fresh
// summary starts with an unchecked Privacy box
watch(() => props.summary, () => { privacyFlag.value = false; });



const md = new MarkdownIt({
	breaks: true,
	linkify: true,
	typographer: true
});

const summaryText = computed(() => {
	if (Array.isArray(props.summary)) {
		return props.summary.join('\n');
	}
	if (props.summary && typeof props.summary === 'object') {
		return JSON.stringify(props.summary, null, 2);
	}
	return props.summary || '';
});

const renderedSummary = computed(() => md.render(summaryText.value));

// Renders the markdown into a hidden iframe and triggers the browser's
// print dialog scoped to that frame — "Save as PDF" is a native target
// there. This keeps formatting (headings, bold, lists, umlauts) without a
// PDF library, and avoids popup blockers entirely.
const downloadPdf = () => {
	const css = `
		body { font-family: system-ui, -apple-system, sans-serif; color: #1f2937;
		       max-width: 720px; margin: 2.5rem auto; line-height: 1.6; }
		h1, h2, h3 { color: #111827; margin: 0.8em 0 0.4em; }
		code { background: #f1f5f9; padding: 0.1rem 0.35rem; border-radius: 4px; }
		pre { background: #0b1220; color: #e5e7eb; padding: 0.8rem; border-radius: 8px;
		      white-space: pre-wrap; }
			li.doc-excluded { color: #9ca3af; }
		li.doc-excluded a { color: #9ca3af; }
		/* change: ai-act-feedback-ui — header AI marking in the export */
		.pdf-head { display: flex; align-items: center; gap: 14px; }
		.pdf-head img { height: 26px; width: auto; flex-shrink: 0; }
		.pdf-head h1 { margin: 0; flex: 1; }
		.ai-disclaimer { color: #dc2626; font-weight: 600; font-size: 0.85rem;
		                 margin: 0.3em 0 0.8em; }
		@media print { body { margin: 1cm auto; } }
	`;
	const iframe = document.createElement('iframe');
	Object.assign(iframe.style, {
		position: 'fixed', width: '0', height: '0', border: '0', visibility: 'hidden',
	});
	document.body.appendChild(iframe);

	const doc = iframe.contentDocument || iframe.contentWindow.document;
	// full document list with status (all files, not just the considered
	// ones — the printout should document the complete selection state)
	const fileListHtml = props.files.length
		? `<h2>Dokumente</h2><ul>` +
		  props.files.map(f => {
				const name = f.downloadUrl
					? `<a href="${f.downloadUrl}">${f.name ?? f.oparlKey}</a>`
					: (f.name ?? f.oparlKey);
				const status = f.excluded
					? ` <em>(nicht berücksichtigt)</em>`
					: '';
				return `<li class="${f.excluded ? 'doc-excluded' : ''}">${name}${status}</li>`;
			}).join('') + `</ul>`
		: '';
	doc.open();
	doc.write(
		`<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">` +
		`<title>RISKI Zusammenfassung</title><style>${css}</style></head><body>` +
		// change: ai-act-feedback-ui — the export is a publish path: it
		// carries the header AI icon + disclaimer (Art. 50(4) disclosure)
		`<div class="pdf-head"><h1>RISKI Zusammenfassung</h1>` +
		`<img src="${AI_MODIFIED_URL}" alt="KI-modifiziert" title="KI-modifiziert"></div>` +
		`<p class="ai-disclaimer">${instance.aiDisclaimer}</p>` +
		`${renderedSummary.value}${fileListHtml}</body></html>`
	);
	doc.close();

	let printed = false;
	const doPrint = () => {
		if (printed) return;
		printed = true;
		try {
			iframe.contentWindow.focus();
			iframe.contentWindow.print();
		} catch (e) { /* ignore — user can reload */ }
	};
	// wait for the marking SVG before printing (fallback timer below)
	const printWhenReady = (win) => {
		const imgs = Array.from((win.document && win.document.images) || []);
		if (!imgs.length || imgs.every((i) => i.complete)) { doPrint(); return; }
		let left = imgs.length;
		imgs.forEach((i) => {
			i.addEventListener('load', () => { if (--left === 0) doPrint(); });
			i.addEventListener('error', () => { if (--left === 0) doPrint(); });
		});
	};
	// remove the iframe once the dialog closes (print, save, or cancel)
	iframe.contentWindow.addEventListener('afterprint', () => setTimeout(() => iframe.remove(), 300));
	iframe.onload = () => printWhenReady(iframe.contentWindow);
	setTimeout(() => printWhenReady(iframe.contentWindow), 250); // fallback if onload already fired
};
</script>

<style scoped>
.summary-card {
	margin: 0 auto 24px;
	max-width: 1200px;
	background: white;
	border-radius: 12px;
	box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
	padding: 24px;
	margin-bottom: 24px;
	border: 1px solid #e5e7eb;
}

.summary-header {
	margin: 0 0 16px 0;
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	flex-wrap: wrap; /* change: ai-act-feedback-ui — headline row wraps on small screens */
}

.header-actions {
	display: flex;
	gap: 8px;
	align-items: center;
	flex-wrap: wrap;
}

.refine-btn {
	background: white;
	color: #667eea;
	border: 1px solid #667eea;
	padding: 8px 16px;
	border-radius: 6px;
	font-weight: 500;
	cursor: pointer;
	transition: background 0.2s ease, color 0.2s ease;
	white-space: nowrap;
}

.refine-btn:hover {
	background: #667eea;
	color: white;
}

.refine-btn:disabled {
	opacity: 0.6;
	cursor: wait;
}

.pdf-btn {
	background: #667eea;
	color: white;
	border: none;
	padding: 8px 16px;
	border-radius: 6px;
	font-weight: 500;
	cursor: pointer;
	transition: background 0.2s ease;
	white-space: nowrap;
}

.pdf-btn:hover {
	background: #5a6fd6;
}

.summary-header h2 {
	margin: 0;
	font-size: 1.125rem;
	font-weight: 600;
	color: #1f2937;
	border-bottom: 2px solid #667eea;
	padding-bottom: 8px;
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	flex: 1;
	flex-wrap: wrap; /* change: ai-act-feedback-ui — allow wrapping */
}

.disclaimer {
	font-weight: 600;
	color: red;
	margin-left: 8px;
	margin-right:auto;

}

.ai-mark {
	height: 20px;
	width: auto;
	vertical-align: middle;
	margin-left: 6px;
	flex-shrink: 0; /* change: ai-act-feedback-ui — icon never squeezed */
}

.loading-note {
	display: inline-flex;
	align-items: center;
	gap: 8px;
	font-size: 0.85rem;
	font-weight: 400;
	color: #6b7280;
}

.map-note {
	color: #667eea;
}

.header-spinner {
	width: 14px;
	height: 14px;
	border: 2.5px solid #e5e7eb;
	border-top-color: #667eea;
	border-radius: 50%;
	animation: spin 0.8s linear infinite;
	display: inline-block;
}

@keyframes spin {
	to { transform: rotate(360deg); }
}

.summary-body {
	padding: 0;
	color: #334155;
	line-height: 1.65;
}

.summary-body :deep(h1),
.summary-body :deep(h2),
.summary-body :deep(h3) {
	color: #111827;
	margin: 0.6em 0 0.35em;
}

.summary-body :deep(p) {
	margin: 0.55em 0;
}

.summary-body :deep(ul),
.summary-body :deep(ol) {
	padding-left: 1.2rem;
	margin: 0.45em 0;
}

.summary-body :deep(code) {
	background: #f1f5f9;
	padding: 0.1rem 0.35rem;
	border-radius: 4px;
	font-size: 0.9em;
}

.summary-body :deep(pre) {
	background: #0b1220;
	color: #e5e7eb;
	border-radius: 8px;
	padding: 0.8rem;
	overflow-x: auto;
}

/* interactive file list (change: summary-refine-file-control) */
.file-list {
	margin-top: 16px;
	border-top: 1px solid #e5e7eb;
	padding-top: 10px;
}

/* change: ai-act-feedback-ui — card footer marking + feedback strip */
.summary-footer {
	margin-top: 16px;
	border-top: 1px solid #e5e7eb;
	padding-top: 12px;
}

.ai-mark {
	height: 32px;
	width: auto;
	vertical-align: middle;
	margin-left: 6px;
}

.footer-mark .ai-mark {
	height: 36px;
	margin-left: 0;
}

.feedback-row {
	display: flex;
	align-items: center;
	gap: 10px;
	flex-wrap: wrap;
	margin-top: 10px;
}

.fb-label {
	font-size: 0.85rem;
	color: #4b5563;
}

.fb-btn {
	background: white;
	color: #334155;
	border: 1px solid #cbd5e1;
	padding: 4px 14px;
	border-radius: 999px;
	font-size: 0.85rem;
	cursor: pointer;
	transition: background 0.15s ease, border-color 0.15s ease;
}

.fb-btn:hover:not(:disabled) {
	background: #f1f5f9;
	border-color: #94a3b8;
}

.fb-btn:disabled {
	opacity: 0.55;
	cursor: default;
}

.fb-privacy {
	display: inline-flex;
	align-items: center;
	gap: 5px;
	font-size: 0.85rem;
	color: #4b5563;
	cursor: pointer;
	margin-left: 4px;
}

.fb-warn {
	display: inline-flex;
	align-items: center;
	justify-content: center;
	width: 16px;
	height: 16px;
	border: 1.5px solid #f59e0b;
	color: #b45309;
	border-radius: 50%;
	font-size: 0.72rem;
	font-weight: 700;
	line-height: 1;
}

.fb-explain {
	margin: 8px 0 0;
	font-size: 0.78rem;
	color: #6b7280;
	max-width: 720px;
}

.fb-ack {
	margin: 8px 0 0;
	font-size: 0.85rem;
	color: #166534;
}

.fb-error {
	margin: 8px 0 0;
	font-size: 0.85rem;
	color: #b91c1c;
}

.file-list-toggle {
	background: none;
	border: none;
	color: #6b7280;
	font-size: 0.85rem;
	cursor: pointer;
	padding: 4px 0;
}

.via-label {
	margin: 8px 0 2px;
	font-size: 0.75rem;
	font-weight: 600;
	text-transform: uppercase;
	letter-spacing: 0.04em;
	color: #764ba2;
}

.file-items {
	list-style: none;
	margin: 6px 0 0;
	padding: 0;
}

.file-item {
	display: flex;
	align-items: center;
	gap: 8px;
	padding: 4px 0;
	font-size: 0.9rem;
	cursor: pointer;
}

.file-item input {
	cursor: pointer;
}

.file-item.excluded .file-name {
	text-decoration: line-through;
	color: #9ca3af;
}

.file-num {
	color: #6b7280;
	font-size: 0.8rem;
	min-width: 52px;
}

.file-name {
	color: #667eea;
	text-decoration: none;
}

a.file-name:hover {
	text-decoration: underline;
}


@media (max-width: 768px) {
	.summary-card {
		padding: 16px;
	}
}
</style>
