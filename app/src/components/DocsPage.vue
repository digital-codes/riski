<script setup>
// change: site-menu — Dokumentationsseite: was riski ist, welche
// RAG-Operationen implementiert sind und wie Nutzer:innen damit arbeiten.
import { instance } from '../instanceStore.js';

const sections = [
  {
    id: 'was-ist-riski',
    title: 'Was ist riski?',
    subtitle: 'riski ist ein Experiment!',
    paragraphs: [
      'riski macht den Inhalt des Karlsruher Ratsinformationssystems (RIS) — der Open-Data-Plattform der Stadt Karlsruhe — durchsuchbar und erklärbar. Das RIS enthält Sitzungen, Tagesordnungspunkte, Beschlussvorlagen („Papers“), Anträge, Anfragen und dazugehörige PDF-Dokumente im OParl-Format.',
      'Aus diesen Daten baut riski eine durchsuchbare Wissensbasis und beantwortet Fragen in natürlicher Sprache: „Was wurde zum Rückbau der Herrenalber Straße beschlossen?“ — mit Belegen, Zeitachse, Netzwerk und Karte.',
      'riski nutzt Sprachmodelle und andere KI-Techniken, um die Inhalte zu analysieren, zu verstehen und in natürlicher Sprache zu beantworten.',
      'Die Antworten sind nicht verlässlich! Jedenfalls noch nicht. Das wollen wir verbessern, darum bauen wir diese Plattform.',
      'Die beiden Hauptgründe für die Unzuverlässigkeit der Antworten sind:',
  ],
  bullets: [
        'Die Antworten werden von KI Modellen erzeugt. Alle KI-Methoden sind konstruktionsbedingt fehlerbehaftet. \
        Wir merken das nicht immer, weil viele Fehler versteckt sind.',
        'Die Dokumente aus dem RIS sind nicht strukturiert und nicht auf maschinelle Weiterverarbeitung optimiert. \
        Die KI-Modelle müssen die Fakten erraten. Manchmal klappt das, manchmal nicht.'
      ]
  },
  {
    id: 'oparl',
    title: 'OParl-Struktur — Reverse-Engineering der Daten',
    paragraphs: [
      'Der OParl-Endpunkt des RIS stellt die Daten als verknüpfte Objekte bereit (System, Body, Organization, Person, Meeting, AgendaItem, Paper, File, Consultation, Location, Membership, LegislativeTerm).',
      'riski crawlt diesen Endpunkt inkrementell (nur Änderungen seit dem letzten Lauf), validiert die Antwortseiten gegen den bisherigen Stand und importiert alles in ein relationales PostgreSQL-Schema. Die verstreuten Fremdschlüssel- und Verweisstrukturen des OParl-Formats werden dabei automatisch rekonstruiert („Reverse-Engineering“): welche Vorlage gehört zu welchem Tagesordnungspunkt, welche Sitzung berät ihn, welche PDFs hängen daran. Genau diese Verknüpfungen bilden später das Netzwerk und die Zeitachse.',
    ],
    bullets: [],
  },
  {
    id: 'suche',
    title: 'Vektor- und Fuzzy-Suche (hybrid recall)',
    paragraphs: [
      'Die Suche kombiniert mehrere Signale und führt sie mit einem RRF-Fusionsverfahren zusammen:',
    ],
    bullets: [
      'Lexikalische Suche — fehlertolerante („fuzzy“) Textsuche über Namen und Titel, damit auch Schreibvarianten und Tippfehler gefunden werden.',
      'Namens-Vektoren — semantische Einbettungen der Dokument- und Objektnamen; finden passende Dokumente auch ohne exakte Wortübereinstimmung.',
      'Inhalts-Vektoren — Einbettungen des Dokumentinhalts (aus OCR/Extraktion), für inhaltliche Ähnlichkeit über die volle Textlänge.',
      'Neu-Ranking — die Treffer aller Signale werden neu bewertet und zur Antwortmenge („top files“) zusammengeführt. Schwache Kandidaten fließen bewusst nicht in Karte und Netzwerk ein, um die Ergebnisse fokussiert zu halten.',
    ],
  },
  {
    id: 'zusammenfassungen',
    title: 'Dokumenten-Chunks, Zusammenfassungen und Teaser',
    paragraphs: [
      'Vollständige PDFs sind für die Suche zu unhandlich. Deshalb erzeugt riski verdichtete und zerlegte Ebenen:',
    ],
    bullets: [
      'Chunks — große Dokumente (über ~8.000 Zeichen) werden in sinnvolle Abschnitte (an Überschriften orientiert) zerlegt und jeder Abschnitt separat eingebettet: die Suche findet damit auch Inhalte tief im Dokument, und Belege können genau zitiert werden.',
      'Teaser — ein kurzer, automatisch generierter Einstiegstext pro Dokument (schnelle erste Ebene).',
      'Rückführung — alle Ebenen schreibt riski in die Datenbank zurück; die Suche arbeitet über Chunks und Teaser, die Volltexte bleiben abrufbar.',
    ],
  },
  {
    id: 'anreicherungen',
    title: 'Anreicherungen (Enrichments)',
    paragraphs: [
      'Über Suche hinaus verleiht riski den Dokumenten Struktur:',
    ],
    bullets: [
      'Georeferenzen — Straßen und Stadtteile, die in Dokumenten und Tagesordnungspunkten genannt werden, werden verknüpft und geo-kodiert (Grundlage der Karte). Adressblock-Fundstellen (Briefköpfe, Kontaktzeilen) filtert ein zweistufiges Verfahren heraus: ein deterministischer Adresszeilen-Check plus ein LLM-Gütegate, damit nur inhaltlich gemeinte Nennungen auf der Karte landen.',
      'Dokumenttyp-Tags — Beschlussvorlage, Anfrage, Antrag u. a. werden aus Papertyp, Namensmustern und (falls nötig) Teasern abgeleitet.',
      'Namens-Vektoren — Einbettungen für die Namen aller OParl-Objekte (Grundlage des semantischen Netzwerks).',
    ],
  },
  {
    id: 'ergebnis',
    title: 'Ergebnis-Zusammenfassung (query-guided)',
    paragraphs: [
      'Auf die Treffermenge Ihrer Frage läuft eine fragegeleitete Zusammenfassung: ein Sprachmodell fasst ALLE gefundenen Dokumente bezogen auf Ihre Frage zusammen — mit nummerierter Dokumentenliste, Berücksichtigungsvermerk pro Dokument und Angabe, welche Dokumente nicht berücksichtigt wurden.',
      'Dazu entstehen auf einen Schlag: das Netzwerk der beteiligten OParl-Objekte, die Zeitachse der Ereignisse und die Karte der genannten Orte. Ergebnisse werden stufenweise geladen: Dokumentenliste sofort, Zeitachse und Netzwerk folgen, die Zusammenfassung wird nachgereicht.',
      'Sie können die Antwort verfeinern („Verfeinern“ = Zusammenfassung mit Volltexten neu erzeugen) und einzelne Dokumente abwählen — Netzwerk, Karte und Zusammenfassung passen sich sofort an.',
      'Wenn Fakten aus dem Grounding oder Wissens-Graphen zur Verfügung stehen, werden sie hier eingebaut.',
    ],
    bullets: [],
  },
  {
    id: 'interaktion',
    title: 'So interagieren Sie mit riski',
    paragraphs: ['Die Seite „Das RIS“ bündelt alles hinter einer Suchzeile:'],
    bullets: [
      'Frage stellen — einfach in normalem Deutsch formulieren; auch Stichworte genügen (z. B. „theatersanierung“).',
      'Antwort lesen — die Zusammenfassung nennt jedes berücksichtigte Dokument mit Nummer; die Dokumentenliste darunter führt alle Treffer mit Download-Link.',
      'Dokumente steuern — Häkchen in der Liste abwählen oder setzen: Zusammenfassung, Karte und Netzwerk aktualisieren sich.',
      'Netzwerk erkunden — Knoten anklicken öffnet Details; per Klick lassen sich Nachbarn eines Knotens nachladen.',
      'Zeitachse und Karte — wann wurde was beraten und entschieden, und welche Orte sind betroffen.',
      'Verfeinern — für eine tiefere Antwort auf Basis der Volltexte.',
    ],
  },
  {
    id: 'mitmachen',
    title: 'So helfen Sie mit',
    subtitle: 'Geben Sie Feedback',
    paragraphs: ['Am Ende der Zusammenfassungen gibt es Feedback-Möglichkeiten: War die Antwort gut oder schlecht?',
    'Wenn der Text falsche Aussagen macht, oder Angaben zu Personen enthält, die nicht korrekt sind, markieren Sie dies mit der Privacy Checkbox.'
    ],  
    bullets: [],
  },
];

const planned = {
  title: 'Ausblick: Wissen statt nur Suche',
  body: 'riski ist ein Forschungsprototyp — wir arbeiten an weiteren Funktionen. Insbesondere planen wir, strukturiertes Wissen aus den Dokumenten zu extrahieren, um die Suche schneller und zuverlässiger zu machen (Stichworte: Grounding,Wissensgraph). Mehr dazu auf der Seite Wissen.',
};

const related = {
  title: 'Verwandte Projekte & Quellen',
  intro: 'riski steht nicht im Vakuum — mehrere Projekte erschließen das Ratsinformationssystem und RAG-Forschung begleitet unsere Entwicklung:',
  items: [
    // first entry from the instance config (data sources); KA default below
    {
      name: instance.dataSources[0]?.name || 'Sitzungskalender der Stadt Karlsruhe',
      url: instance.dataSources[0]?.url || 'https://sitzungskalender.karlsruhe.de/db/ratsinformation/start',
      text: 'die offizielle Quelle (Kalender, Gremien, Mandate, Recherche) — riski ersetzt ihn nicht, sondern baut auf denselben OParl-Daten auf und ergänzt Aufbereitung und Beantwortung.',
    },
    {
      name: 'GemeinderatsRadar',
      url: 'https://maxliesegang.github.io/karlsruhe-oparl-viewer/',
      text: 'Vorlagen-Browse mit Filtern (Jahr, Typ, Stadtteil), Sitzungskalender-Download und Feeds — Lob für die saubere Explorationssicht.',
    },
    {
      name: 'Desinformationssystem (DIS)',
      url: 'https://dis.delphi.tools',
      text: 'tägliches Volltext-Archiv mit Facetten, Einbringer-Erkennung und Abstimmungs-Auswertung — Pionier beim HTML-Scraping des RIS.',
    },
    {
      name: 'LightRAG',
      url: 'https://github.com/HKUDS/LightRAG',
      text: 'Forschungs-Framework für graph-basiertes RAG (Entitäten/Beziehungen per LLM, dual-level retrieval) — verwandt mit unserem Netzwerk-Ansatz; die zuverlässige Graph-Extraktion aus unstrukturierten Ratstexten bleibt die offene Kernfrage, an der wir arbeiten.',
    },
  ],
};

const models = {
  title: 'Verwendete Modelle',
  intro: 'riski nutzt verschiedene Modelle für die Verarbeitung und Analyse von Ratsinformationen:',
  items: [
    // first entry from the instance config (data sources); KA default below
    {
      name: 'Text-Embedding-Modell',
      type: 'BGE/M3',
      providers: ['Ionos, Ollama'],
      text: 'Modell zur Erzeugung von Text-Embeddings, die für semantische Suche und Ähnlichkeitsberechnungen verwendet werden.'
    },
    {
     name: 'SystemOne Decision Modell',
      type: 'Metis',
      providers: ['GreenPT'],
      text: 'Modell zur Einordnung der Anfrage (Intent decoding).'
    },
    {
      name: 'Summary-LLM (Chat-Sprachmodell)',
      type: 'Mistral-small',
      providers: ['Mistral', 'Ionos'],
      text: 'Modell zur Erzeugung der Textzusammenfassungen.'
    },
    {
      name: 'Grounding-LLM (Chat-Sprachmodell)',
      type: 'Granite-4.2-30B',
      providers: ['Huggingface'],
      text: 'Modell zur Extraktion relevanter Informationen aus unstrukturierten Ratstexten.'
    },
  ],
};

// hash router owns location.hash — section jumps must scroll manually
// (href="#section" would navigate away to the home route)
function scrollTo(id) {
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: 'smooth' });
}
</script>

<template>
  <div class="docs">
    <header class="docs-header">
      <h1>Dokumentation</h1>
      <p class="docs-sub">
        Was riski ist, wie es funktioniert und wie Sie es benutzen.
      </p>
    </header>

    <nav class="docs-toc" aria-label="Inhalt">
      <span class="toc-title">Inhalt</span>
      <a v-for="s in sections" :key="s.id" href="#/dokumentation" class="toc-link"
         @click.prevent="scrollTo(s.id)">{{ s.title }}</a>
    </nav>

    <section v-for="s in sections" :id="s.id" :key="s.id" class="docs-section">
      <h2>{{ s.title }}</h2>
      <h3 v-if="s.subtitle">{{ s.subtitle }}</h3>
      <p v-for="(p, i) in s.paragraphs" :key="`p${i}`">{{ p }}</p>
      <ul v-if="s.bullets.length" class="docs-list">
        <li v-for="(b, i) in s.bullets" :key="`b${i}`">
          <strong>{{ b.split(' — ')[0] }}</strong>{{ b.includes(' — ') ? ' — ' + b.split(' — ').slice(1).join(' — ') : '' }}
        </li>
      </ul>
    </section>

    <section class="docs-planned">
      <h2>{{ planned.title }}</h2>
      <p>{{ planned.body }}</p>
      <a href="#/wissen" class="planned-link" @click="$emit('navigate', '/wissen')">Zur Seite Wissen →</a>
    </section>

    <section class="docs-related">
      <h2>{{ related.title }}</h2>
      <p>{{ related.intro }}</p>
      <ul>
        <li v-for="r in related.items" :key="r.name">
          <a :href="r.url" target="_blank" rel="noopener noreferrer" class="related-name">{{ r.name }}</a>
          — {{ r.text }}
        </li>
      </ul>
    </section>

    <section class="docs-model">
      <h2>{{ models.title }}</h2>
      <p>{{ models.intro }}</p>
      <ul>
        <li v-for="r in models.items" :key="r.name">
          <strong class="model-name">{{ r.name }}</strong>
          — <em>{{ r.type }}</em>
          (Anbieter: {{ r.providers.join(', ') }})
          — {{ r.text }}
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.docs {
  max-width: 900px;
  margin: 0 auto;
  padding: 24px 20px 48px;
  font-family: system-ui, -apple-system, sans-serif;
  color: #1f2937;
}

.docs-header {
  margin-bottom: 16px;
}

.docs-header h1 {
  margin: 0 0 6px;
  font-size: 1.6rem;
}

.docs-sub {
  margin: 0;
  color: #6b7280;
}

.docs-toc {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  padding: 14px 16px;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  margin-bottom: 24px;
}

.toc-title {
  font-weight: 600;
  font-size: 0.88rem;
  color: #374151;
  margin-right: 4px;
}

.toc-link {
  font-size: 0.88rem;
  color: #667eea;
  text-decoration: none;
}

.toc-link:hover {
  text-decoration: underline;
}

.docs-section {
  scroll-margin-top: 90px;
  margin-bottom: 28px;
}

.docs-section h2 {
  font-size: 1.15rem;
  margin: 0 0 10px;
  padding-bottom: 6px;
  border-bottom: 2px solid #667eea;
}

.docs-section h3 {
  font-size: 1.1rem;
  margin: 0 0 10px;
  padding-bottom: 4px;
  color: red;
  font-weight: 800;
}

.docs-section p {
  margin: 0 0 10px;
  line-height: 1.65;
  font-size: 0.95rem;
}

.docs-list {
  margin: 0 0 10px;
  padding-left: 22px;
  line-height: 1.65;
  font-size: 0.95rem;
}

.docs-list li {
  margin-bottom: 6px;
}

.docs-planned {
  padding: 16px 18px;
  background: #f5f3ff;
  border: 1px solid #ddd6fe;
  border-radius: 10px;
}

.docs-planned h2 {
  font-size: 1.05rem;
  margin: 0 0 8px;
  border: none;
  padding: 0;
  color: #5b21b6;
}

.docs-planned p {
  margin: 0 0 8px;
  line-height: 1.6;
  font-size: 0.93rem;
}

.planned-link {
  color: #667eea;
  font-weight: 600;
  text-decoration: none;
  font-size: 0.93rem;
}

.planned-link:hover {
  text-decoration: underline;
}

.docs-related {
  margin-top: 24px;
}

.docs-related h2 {
  font-size: 1.05rem;
  margin: 0 0 10px;
  padding-bottom: 6px;
  border-bottom: 2px solid #764ba2;
}

.docs-related p {
  margin: 0 0 10px;
  line-height: 1.6;
  font-size: 0.93rem;
  color: #6b7280;
}

.docs-related ul {
  margin: 0;
  padding-left: 20px;
  line-height: 1.65;
  font-size: 0.93rem;
}

.docs-related li {
  margin-bottom: 8px;
}

.related-name {
  color: #667eea;
  font-weight: 600;
  text-decoration: none;
}

.related-name:hover {
  text-decoration: underline;
}

.docs-model {
  margin-top: 24px;
}

.docs-model h2 {
  font-size: 1.05rem;
  margin: 0 0 10px;
  padding-bottom: 6px;
  border-bottom: 2px solid #764ba2;
}

.docs-model p {
  margin: 0 0 10px;
  line-height: 1.6;
  font-size: 0.93rem;
  color: #6b7280;
}

.docs-model ul {
  margin: 0;
  padding-left: 20px;
  line-height: 1.65;
  font-size: 0.93rem;
}

.docs-model li {
  margin-bottom: 8px;
}

.model-name {
  color: #667eea;
  font-weight: 600;
  text-decoration: none;
}

.model-name:hover {
  text-decoration: underline;
}


</style>
