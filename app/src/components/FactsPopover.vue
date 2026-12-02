<template>
	<span class="facts-wrap" ref="wrap">
		<button type="button" class="facts-btn" aria-haspopup="dialog"
				:aria-expanded="open ? 'true' : 'false'"
				@click="open = !open"
				title="Extrahierte Fakten aus dem geprüften Beschlusskontext">
			Fakten
		</button>
		<div v-if="open" class="facts-pop" role="dialog" aria-label="Extrahierte Fakten">
			<div class="facts-head">Extrahierte Fakten (kg)</div>
			<dl class="facts-body">
				<template v-for="(field, i) in fields" :key="i">
					<dt>{{ field.label }}</dt>
					<dd>{{ field.value }}</dd>
				</template>
			</dl>
		</div>
	</span>
</template>

<script setup>
// change: kg-grounding-priority (D5) — data-driven "Fakten" control on the
// summary document list: shown only when the file entry carries grounding
// metadata; opens a read-only popover with the extracted response facts
// (no extra fetch). Closes on a second activation or an outside click.
import { computed, onBeforeUnmount, ref, watch } from 'vue';

const props = defineProps({
	grounding: {
		type: Object,
		default: null
	}
});

const open = ref(false);
const wrap = ref(null);
const fields = computed(() => props.grounding?.fields ?? []);

function onDocClick(ev) {
	if (open.value && wrap.value && !wrap.value.contains(ev.target)) {
		open.value = false;
	}
}

watch(open, (v) => {
	if (v) document.addEventListener('click', onDocClick);
	else document.removeEventListener('click', onDocClick);
});
onBeforeUnmount(() => document.removeEventListener('click', onDocClick));
</script>

<style scoped>
.facts-wrap {
	position: relative;
	display: inline-block;
	margin-left: 8px;
}

.facts-btn {
	font-size: 0.78em;
	padding: 1px 8px;
	border-radius: 10px;
	border: 1px solid var(--border, #c8c8c8);
	background: var(--surface, #f7f7f7);
	color: var(--text, #222);
	cursor: pointer;
}

.facts-btn:hover,
.facts-btn[aria-expanded="true"] {
	background: var(--accent-soft, #e8eef5);
	border-color: var(--accent, #2b6cb0);
}

.facts-pop {
	position: absolute;
	z-index: 30;
	top: calc(100% + 6px);
	left: 0;
	min-width: 240px;
	max-width: 340px;
	padding: 10px 12px;
	background: var(--surface, #fff);
	border: 1px solid var(--border, #c8c8c8);
	border-radius: 6px;
	box-shadow: 0 4px 14px rgba(0, 0, 0, 0.14);
	text-align: left;
}

.facts-head {
	font-size: 0.78em;
	font-weight: 600;
	color: var(--accent, #2b6cb0);
	margin-bottom: 6px;
}

.facts-body {
	display: grid;
	grid-template-columns: auto 1fr;
	gap: 3px 10px;
	margin: 0;
	font-size: 0.85em;
}

.facts-body dt {
	font-weight: 600;
	white-space: nowrap;
}

.facts-body dd {
	margin: 0;
	overflow-wrap: anywhere;
}
</style>
