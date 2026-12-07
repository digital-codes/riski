--
-- PostgreSQL database dump
--

\restrict iub075clDqDFmMxK47GokeyUXOOsxiqdI7Nlg9MeyAFX4t7Q75n7MeYaaGryEbg

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: tag_retired; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA tag_retired;


--
-- Name: SCHEMA tag_retired; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA tag_retired IS 'read-only legacy tag tables retired 2026-12-02 after migration to tag_assignments (change: adopt-rismdl-tag-schema); content preserved, 6 unregistered-LLM rows excluded from migration by design';


--
-- Name: fuzzystrmatch; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS fuzzystrmatch WITH SCHEMA public;


--
-- Name: EXTENSION fuzzystrmatch; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION fuzzystrmatch IS 'determine similarities and distance between strings';


--
-- Name: pg_trgm; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;


--
-- Name: EXTENSION pg_trgm; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION pg_trgm IS 'text similarity measurement and index searching based on trigrams';


--
-- Name: vector; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;


--
-- Name: EXTENSION vector; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION vector IS 'vector data type and ivfflat and hnsw access methods';


--
-- Name: kg_signal_priority(text); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.kg_signal_priority(sig text) RETURNS integer
    LANGUAGE sql IMMUTABLE
    AS $$
        SELECT CASE sig
            WHEN 'db-column' THEN 6
            WHEN 'column' THEN 6
            WHEN 'protocol' THEN 5
            WHEN 'regex' THEN 4
            WHEN 'vector' THEN 3
            WHEN 'db-partial' THEN 2
            ELSE 1
        END
    $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: AgendaItem; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgendaItem" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    end_date timestamp without time zone,
    name character varying(256),
    number character varying(256),
    order_col bigint,
    public boolean,
    result character varying(256),
    start_date timestamp without time zone,
    "consultationSid" bigint,
    "meetingSid" bigint
);


--
-- Name: AgendaItem__auxiliaryFile__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgendaItem__auxiliaryFile__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: AgendaItem__consultation__Consultation; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgendaItem__consultation__Consultation" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: AgendaItem__meeting__Meeting; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgendaItem__meeting__Meeting" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: AgendaItem_name_vecs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."AgendaItem_name_vecs" (
    oparl_key character varying(500) NOT NULL,
    embedding public.vector(1024) NOT NULL
);


--
-- Name: AgendaItem_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."AgendaItem_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AgendaItem_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."AgendaItem_sid_seq" OWNED BY public."AgendaItem".sid;


--
-- Name: Body; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Body" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    agendaitem character varying(256),
    consultation character varying(256),
    contactemail character varying(256),
    contactname character varying(256),
    file character varying(256),
    legislativetermlist character varying(256),
    licensevalidsince timestamp without time zone,
    locationlist character varying(256),
    meeting character varying(256),
    membership character varying(256),
    name character varying(256),
    oparlsince timestamp without time zone,
    organization character varying(256),
    paper character varying(256),
    person character varying(256),
    shortname character varying(256),
    website character varying(256),
    "systemSid" bigint
);


--
-- Name: Body__legislativeTerm__LegislativeTerm; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Body__legislativeTerm__LegislativeTerm" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Body__system__System; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Body__system__System" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Body_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Body_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Body_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Body_sid_seq" OWNED BY public."Body".sid;


--
-- Name: Consultation; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Consultation" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    authoritative boolean,
    role character varying(256),
    "agendaItemSid" bigint,
    "meetingSid" bigint,
    "paperSid" bigint,
    deleted boolean
);


--
-- Name: Consultation__agendaItem__AgendaItem; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Consultation__agendaItem__AgendaItem" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Consultation__meeting__Meeting; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Consultation__meeting__Meeting" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Consultation__organization__Organization; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Consultation__organization__Organization" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Consultation__paper__Paper; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Consultation__paper__Paper" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Consultation_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Consultation_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Consultation_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Consultation_sid_seq" OWNED BY public."Consultation".sid;


--
-- Name: District; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."District" (
    id integer NOT NULL,
    name character varying(255) NOT NULL,
    number integer,
    "timestamp" timestamp without time zone,
    geo bytea
);


--
-- Name: District_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."District_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: District_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."District_id_seq" OWNED BY public."District".id;


--
-- Name: Districts_items_AgendaItems; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Districts_items_AgendaItems" (
    id integer NOT NULL,
    district_id integer NOT NULL,
    agendaitem_id integer NOT NULL,
    name_match character varying(255) NOT NULL,
    created_at timestamp without time zone,
    gate_status character varying(16),
    gate_reason character varying(255),
    gated_at timestamp without time zone,
    gate_model character varying(64)
);


--
-- Name: Districts_items_AgendaItems_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Districts_items_AgendaItems_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Districts_items_AgendaItems_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Districts_items_AgendaItems_id_seq" OWNED BY public."Districts_items_AgendaItems".id;


--
-- Name: Districts_items_Files; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Districts_items_Files" (
    id integer NOT NULL,
    district_id integer NOT NULL,
    file_id integer NOT NULL,
    name_match character varying(255) NOT NULL,
    created_at timestamp without time zone,
    gate_status character varying(16),
    gate_reason character varying(255),
    gated_at timestamp without time zone,
    gate_model character varying(64)
);


--
-- Name: Districts_items_Files_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Districts_items_Files_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Districts_items_Files_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Districts_items_Files_id_seq" OWNED BY public."Districts_items_Files".id;


--
-- Name: File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."File" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    accessurl character varying(256),
    date timestamp without time zone,
    downloadurl character varying(256),
    filename character varying(256),
    mimetype character varying(256),
    name character varying(256),
    content text,
    teaser text,
    deleted boolean,
    teaser_pii text,
    "isProtocoll" boolean,
    "protocolResult" text,
    "protocolResultScope" text,
    ext_name character varying(500),
    ext_url text,
    checksum character varying(64),
    checksum_algorithm character varying(16),
    ingested_at timestamp with time zone
);


--
-- Name: File__meeting__Meeting; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."File__meeting__Meeting" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: File__paper__Paper; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."File__paper__Paper" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: File_chunks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."File_chunks" (
    file_sid integer NOT NULL,
    chunk_index integer NOT NULL,
    char_start integer NOT NULL,
    char_end integer NOT NULL,
    text text NOT NULL,
    text_pii text,
    text_tsv tsvector GENERATED ALWAYS AS (to_tsvector('german'::regconfig, text_pii)) STORED
);


--
-- Name: File_name_vecs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."File_name_vecs" (
    oparl_key character varying(500) NOT NULL,
    embedding public.vector(1024) NOT NULL
);


--
-- Name: File_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."File_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: File_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."File_sid_seq" OWNED BY public."File".sid;


--
-- Name: LegislativeTerm; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."LegislativeTerm" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    name character varying(256),
    startdate timestamp without time zone,
    "bodySid" bigint
);


--
-- Name: LegislativeTerm__body__Body; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."LegislativeTerm__body__Body" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: LegislativeTerm_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."LegislativeTerm_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: LegislativeTerm_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."LegislativeTerm_sid_seq" OWNED BY public."LegislativeTerm".sid;


--
-- Name: Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Location" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    description character varying(256),
    locality character varying(256),
    postalcode character varying(256),
    room character varying(256),
    streetaddress character varying(256),
    sublocality character varying(256),
    deleted boolean
);


--
-- Name: Location_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Location_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Location_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Location_sid_seq" OWNED BY public."Location".sid;


--
-- Name: Meeting; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    end_date timestamp without time zone,
    name character varying(256),
    start_date timestamp without time zone,
    "invitationSid" bigint,
    "locationSid" bigint,
    "resultsProtocolSid" bigint,
    "verbatimProtocolSid" bigint,
    date timestamp without time zone,
    deleted boolean
);


--
-- Name: Meeting__agendaItem__AgendaItem; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__agendaItem__AgendaItem" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__auxiliaryFile__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__auxiliaryFile__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__invitation__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__invitation__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__location__Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__location__Location" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__organization__Organization; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__organization__Organization" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__resultsProtocol__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__resultsProtocol__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting__verbatimProtocol__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting__verbatimProtocol__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Meeting_name_vecs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Meeting_name_vecs" (
    oparl_key character varying(500) NOT NULL,
    embedding public.vector(1024) NOT NULL
);


--
-- Name: Meeting_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Meeting_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Meeting_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Meeting_sid_seq" OWNED BY public."Meeting".sid;


--
-- Name: Membership; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Membership" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    enddate timestamp without time zone,
    role character varying(256),
    startdate timestamp without time zone,
    votingright boolean,
    "organizationSid" bigint,
    "personSid" bigint
);


--
-- Name: Membership__organization__Organization; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Membership__organization__Organization" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Membership__person__Person; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Membership__person__Person" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Membership_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Membership_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Membership_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Membership_sid_seq" OWNED BY public."Membership".sid;


--
-- Name: Organization; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Organization" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    classification character varying(256),
    enddate timestamp without time zone,
    meeting character varying(256),
    name character varying(256),
    shortname character varying(256),
    startdate timestamp without time zone,
    "bodySid" bigint,
    "locationSid" bigint
);


--
-- Name: Organization__body__Body; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Organization__body__Body" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Organization__location__Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Organization__location__Location" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Organization__membership__Membership; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Organization__membership__Membership" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Organization_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Organization_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Organization_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Organization_sid_seq" OWNED BY public."Organization".sid;


--
-- Name: Paper; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    date timestamp without time zone,
    name character varying(256),
    papertype character varying(256),
    reference character varying(256),
    "bodySid" bigint,
    deleted boolean
);


--
-- Name: Paper__auxiliaryFile__File; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__auxiliaryFile__File" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__body__Body; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__body__Body" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__consultation__Consultation; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__consultation__Consultation" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__location__Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__location__Location" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__subordinatedPaper__Paper; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__subordinatedPaper__Paper" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__superordinatedPaper__Paper; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__superordinatedPaper__Paper" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper__underDirectionOf__Organization; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper__underDirectionOf__Organization" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Paper_name_vecs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Paper_name_vecs" (
    oparl_key character varying(500) NOT NULL,
    embedding public.vector(1024) NOT NULL
);


--
-- Name: Paper_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Paper_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Paper_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Paper_sid_seq" OWNED BY public."Paper".sid;


--
-- Name: Person; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    affix character varying(256),
    formofaddress character varying(256),
    gender character varying(256),
    web character varying(256),
    "bodySid" bigint,
    "locationSid" bigint,
    "locationObjectSid" bigint,
    deleted boolean
);


--
-- Name: Person__body__Body; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person__body__Body" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Person__locationObject__Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person__locationObject__Location" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Person__location__Location; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person__location__Location" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Person__membership__Membership; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person__membership__Membership" (
    "srcSid" bigint NOT NULL,
    "tgtSid" bigint NOT NULL
);


--
-- Name: Person_meta; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Person_meta" (
    sid bigint NOT NULL,
    created timestamp without time zone DEFAULT now() NOT NULL,
    modified timestamp without time zone,
    name_encrypted bytea NOT NULL,
    algo character varying(64) DEFAULT 'RSA-OAEP-SHA256'::character varying NOT NULL,
    key_id character varying(64),
    access integer DEFAULT 1 NOT NULL,
    person_sid bigint NOT NULL
);

ALTER TABLE ONLY public."Person_meta" FORCE ROW LEVEL SECURITY;


--
-- Name: Person_meta_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Person_meta_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Person_meta_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Person_meta_sid_seq" OWNED BY public."Person_meta".sid;


--
-- Name: Person_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Person_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Person_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Person_sid_seq" OWNED BY public."Person".sid;


--
-- Name: Street; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Street" (
    id integer NOT NULL,
    name character varying(255) NOT NULL,
    text character varying(255) NOT NULL,
    year integer,
    description character varying(4096),
    "timestamp" timestamp without time zone,
    "districtName" character varying(255),
    geo bytea
);


--
-- Name: Street_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Street_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Street_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Street_id_seq" OWNED BY public."Street".id;


--
-- Name: Streets_items_AgendaItems; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Streets_items_AgendaItems" (
    id integer NOT NULL,
    street_id integer NOT NULL,
    agendaitem_id integer NOT NULL,
    name_match character varying(255) NOT NULL,
    created_at timestamp without time zone,
    gate_status character varying(16),
    gate_reason character varying(255),
    gated_at timestamp without time zone,
    gate_model character varying(64)
);


--
-- Name: Streets_items_AgendaItems_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Streets_items_AgendaItems_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Streets_items_AgendaItems_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Streets_items_AgendaItems_id_seq" OWNED BY public."Streets_items_AgendaItems".id;


--
-- Name: Streets_items_Files; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."Streets_items_Files" (
    id integer NOT NULL,
    street_id integer NOT NULL,
    file_id integer NOT NULL,
    name_match character varying(255) NOT NULL,
    created_at timestamp without time zone,
    gate_status character varying(16),
    gate_reason character varying(255),
    gated_at timestamp without time zone,
    gate_model character varying(64)
);


--
-- Name: Streets_items_Files_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."Streets_items_Files_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Streets_items_Files_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."Streets_items_Files_id_seq" OWNED BY public."Streets_items_Files".id;


--
-- Name: System; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."System" (
    sid bigint NOT NULL,
    id bigint,
    "oparlKey" character varying(255) NOT NULL,
    "oparlId" character varying(512) NOT NULL,
    type character varying(255) NOT NULL,
    created timestamp without time zone,
    modified timestamp without time zone,
    data jsonb NOT NULL,
    body character varying(256),
    contactemail character varying(256),
    contactname character varying(256),
    name character varying(256),
    oparlversion character varying(256),
    product character varying(256),
    vendor character varying(256),
    website character varying(256)
);


--
-- Name: System_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."System_sid_seq"
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: System_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."System_sid_seq" OWNED BY public."System".sid;


--
-- Name: contentEmbeddings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."contentEmbeddings" (
    id integer NOT NULL,
    "oparlKey" character varying,
    value public.vector(1024),
    chunk_index integer DEFAULT 0 NOT NULL
);


--
-- Name: contentEmbeddings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."contentEmbeddings_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: contentEmbeddings_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."contentEmbeddings_id_seq" OWNED BY public."contentEmbeddings".id;


--
-- Name: fileStageStatus; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."fileStageStatus" (
    "oparlKey" character varying NOT NULL,
    stage character varying NOT NULL,
    status character varying NOT NULL,
    reason character varying,
    attempts integer NOT NULL,
    "updatedAt" timestamp without time zone NOT NULL
);


--
-- Name: tag_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tag_assignments (
    id integer NOT NULL,
    uid character varying(300) NOT NULL,
    reltype character varying(16) NOT NULL,
    from_uid character varying(300) NOT NULL,
    from_oparl_key character varying(500) NOT NULL,
    concept_uri character varying(300) NOT NULL,
    scheme_uri character varying(300),
    scheme_label character varying(64),
    source character varying(32),
    confidence real DEFAULT 1.0 NOT NULL,
    qualifier_uri character varying(300),
    created_at timestamp without time zone DEFAULT now() NOT NULL,
    CONSTRAINT tag_assignments_reltype_check CHECK (((reltype)::text = ANY ((ARRAY['Tag'::character varying, 'Qualifier'::character varying])::text[]))),
    CONSTRAINT tag_assignments_source_check CHECK (((source)::text = ANY ((ARRAY['llm'::character varying, 'llm-kg'::character varying, 'manual'::character varying, 'name-regex'::character varying, 'oparl-keyword'::character varying, 'papertype'::character varying, 'sysone'::character varying])::text[])))
);


--
-- Name: tag_concept_labels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tag_concept_labels (
    uri character varying(300) NOT NULL,
    label character varying(500) NOT NULL,
    kind character varying(16) NOT NULL,
    parent_uri character varying(300)
);


--
-- Name: file_tags_assoc_compat; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.file_tags_assoc_compat AS
 SELECT a.from_oparl_key AS oparl_key,
    l.label AS tag,
    ( SELECT ql.label
           FROM public.tag_concept_labels ql
          WHERE ((ql.uri)::text = (a.qualifier_uri)::text)) AS qualifier,
    a.scheme_label AS scheme,
    a.source,
    a.confidence
   FROM (public.tag_assignments a
     LEFT JOIN public.tag_concept_labels l ON (((l.uri)::text = (a.concept_uri)::text)))
  WHERE ((a.reltype)::text = 'Tag'::text);


--
-- Name: file_ingest_state; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.file_ingest_state AS
 SELECT file_sid,
    oparl_key,
    download_url,
    api_modified,
    checksum,
    checksum_algorithm,
    ingested_at,
    is_protocol,
    has_chunks,
    has_teaser,
    has_tags,
    has_protocol_scope,
    mdate,
    blob_entry,
        CASE
            WHEN (mdate IS NULL) THEN 'unlinked'::text
            WHEN (mdate < CURRENT_DATE) THEN 'past'::text
            ELSE 'future'::text
        END AS mdate_class,
        CASE
            WHEN (blob_entry IS NULL) THEN 'none'::text
            WHEN ((blob_entry ~~ '%|__invalid__%'::text) OR (blob_entry ~~ '% invalid%'::text)) THEN 'invalid'::text
            WHEN (blob_entry ~~ '% empty%'::text) THEN 'empty'::text
            ELSE 'done'::text
        END AS blob_verdict,
    (has_chunks AND has_teaser AND has_tags AND ((NOT COALESCE(is_protocol, false)) OR has_protocol_scope)) AS fully_ingested,
    COALESCE(((has_chunks AND has_teaser AND has_tags AND ((NOT COALESCE(is_protocol, false)) OR has_protocol_scope)) OR (blob_entry ~~ '% invalid%'::text) OR (blob_entry ~~ '% empty%'::text)), false) AS ingest_done
   FROM ( SELECT f.sid AS file_sid,
            f."oparlKey" AS oparl_key,
            f.downloadurl AS download_url,
            f.modified AS api_modified,
            f.checksum,
            f.checksum_algorithm,
            f.ingested_at,
            COALESCE(f."isProtocoll", false) AS is_protocol,
            (EXISTS ( SELECT 1
                   FROM public."File_chunks" fc
                  WHERE (fc.file_sid = f.sid))) AS has_chunks,
            ((f.teaser IS NOT NULL) AND (f.teaser <> ''::text)) AS has_teaser,
            (EXISTS ( SELECT 1
                   FROM public.file_tags_assoc_compat v
                  WHERE ((v.oparl_key)::text = (f."oparlKey")::text))) AS has_tags,
            (COALESCE(f."protocolResultScope", ''::text) <> ''::text) AS has_protocol_scope,
            ( SELECT min(mm.d) AS min
                   FROM ( SELECT m0.start_date AS d
                           FROM (public."File__meeting__Meeting" fm
                             JOIN public."Meeting" m0 ON ((m0.sid = fm."tgtSid")))
                          WHERE (fm."srcSid" = f.sid)
                        UNION ALL
                         SELECT m1.start_date
                           FROM ((public."AgendaItem__auxiliaryFile__File" aa
                             JOIN public."AgendaItem" a1 ON ((a1.sid = aa."srcSid")))
                             JOIN public."Meeting" m1 ON ((m1.sid = a1."meetingSid")))
                          WHERE (aa."tgtSid" = f.sid)
                        UNION ALL
                         SELECT m2.start_date
                           FROM ((public."AgendaItem__consultation__Consultation" ac
                             JOIN public."Consultation" c2 ON ((c2.sid = ac."tgtSid")))
                             JOIN public."Meeting" m2 ON ((m2.sid = c2."meetingSid")))
                          WHERE (ac."srcSid" = f.sid)
                        UNION ALL
                         SELECT m3.start_date
                           FROM (((public."Paper__auxiliaryFile__File" pa
                             JOIN public."Paper__consultation__Consultation" pc ON ((pc."srcSid" = pa."srcSid")))
                             JOIN public."Consultation" c3 ON ((c3.sid = pc."tgtSid")))
                             JOIN public."Meeting" m3 ON ((m3.sid = c3."meetingSid")))
                          WHERE (pa."tgtSid" = f.sid)
                        UNION ALL
                         SELECT m4.start_date
                           FROM (public."Meeting__auxiliaryFile__File" ma
                             JOIN public."Meeting" m4 ON ((m4.sid = ma."srcSid")))
                          WHERE (ma."tgtSid" = f.sid)
                        UNION ALL
                         SELECT m5.start_date
                           FROM (public."Meeting__resultsProtocol__File" rp
                             JOIN public."Meeting" m5 ON ((m5.sid = rp."srcSid")))
                          WHERE (rp."tgtSid" = f.sid)
                        UNION ALL
                         SELECT m6.start_date
                           FROM (public."Meeting__verbatimProtocol__File" vp
                             JOIN public."Meeting" m6 ON ((m6.sid = vp."srcSid")))
                          WHERE (vp."tgtSid" = f.sid)
                        UNION ALL
                         SELECT m7.start_date
                           FROM (public."Meeting__invitation__File" iv
                             JOIN public."Meeting" m7 ON ((m7.sid = iv."srcSid")))
                          WHERE (iv."tgtSid" = f.sid)) mm
                  WHERE (mm.d IS NOT NULL)) AS mdate,
            ( SELECT (((lb.status)::text || '|'::text) || (lb.reason)::text)
                   FROM public."fileStageStatus" lb
                  WHERE (((lb."oparlKey")::text = (f."oparlKey")::text) AND ((lb.stage)::text = 'blob'::text) AND (f.checksum IS NOT NULL) AND ((lb.reason)::text ~~ ((f.checksum)::text || '%'::text)))
                  ORDER BY lb."updatedAt" DESC
                 LIMIT 1) AS blob_entry
           FROM public."File" f) g;


--
-- Name: kg_crosschecks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_crosschecks (
    pair_id bigint NOT NULL,
    verdict character varying(16) NOT NULL,
    reason text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: kg_file_meta; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_file_meta (
    file_sid integer NOT NULL,
    chunk_count integer NOT NULL
);


--
-- Name: kg_groundings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_groundings (
    pair_id bigint NOT NULL,
    file_sid integer,
    facts_json jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: kg_ingestion_runs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_ingestion_runs (
    stage character varying(32) NOT NULL,
    last_synced_at timestamp with time zone DEFAULT now() NOT NULL,
    last_status character varying(16) NOT NULL,
    last_count integer DEFAULT 0 NOT NULL
);


--
-- Name: kg_pair_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_pair_documents (
    pair_id bigint NOT NULL,
    file_sid integer NOT NULL,
    role character varying(24) NOT NULL,
    verify_note text
);


--
-- Name: kg_pair_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_pair_links (
    prev_pair_id bigint NOT NULL,
    next_pair_id bigint NOT NULL,
    relation character varying(16) DEFAULT 'next'::character varying NOT NULL
);


--
-- Name: kg_pairs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_pairs (
    pair_id bigint NOT NULL,
    paper_sid integer NOT NULL,
    meeting_sid integer NOT NULL,
    paper_oparl text NOT NULL,
    meeting_oparl text NOT NULL,
    session_date date,
    request_type character varying(64),
    outcome character varying(64),
    outcome_confidence real,
    outcome_signal character varying(32),
    pre_stage boolean DEFAULT false NOT NULL,
    status character varying(24) DEFAULT 'identified'::character varying NOT NULL,
    pipeline_version character varying(32),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: kg_pairs_pair_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.kg_pairs_pair_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: kg_pairs_pair_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.kg_pairs_pair_id_seq OWNED BY public.kg_pairs.pair_id;


--
-- Name: kg_statements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.kg_statements (
    id bigint NOT NULL,
    pair_id bigint NOT NULL,
    stage character varying(16) NOT NULL,
    doc_sid integer,
    fields_json jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: kg_statements_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.kg_statements_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: kg_statements_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.kg_statements_id_seq OWNED BY public.kg_statements.id;


--
-- Name: oparlUpdateRunItems; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."oparlUpdateRunItems" (
    id integer NOT NULL,
    run_id integer NOT NULL,
    element_type character varying(255) NOT NULL,
    oparl_id character varying(512) NOT NULL,
    oparl_key character varying(255),
    status character varying(16) NOT NULL,
    recorded_at timestamp with time zone
);


--
-- Name: oparlUpdateRunItems_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."oparlUpdateRunItems_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: oparlUpdateRunItems_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."oparlUpdateRunItems_id_seq" OWNED BY public."oparlUpdateRunItems".id;


--
-- Name: oparlUpdateRunTypeCounts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."oparlUpdateRunTypeCounts" (
    id integer NOT NULL,
    run_id integer NOT NULL,
    element_type character varying(255) NOT NULL,
    new_count integer NOT NULL,
    modified_count integer NOT NULL
);


--
-- Name: oparlUpdateRunTypeCounts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."oparlUpdateRunTypeCounts_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: oparlUpdateRunTypeCounts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."oparlUpdateRunTypeCounts_id_seq" OWNED BY public."oparlUpdateRunTypeCounts".id;


--
-- Name: oparlUpdateRuns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public."oparlUpdateRuns" (
    id integer NOT NULL,
    run_timestamp timestamp with time zone NOT NULL,
    baseline character varying(64),
    end_state character varying(64),
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    success boolean,
    total_new integer NOT NULL,
    total_modified integer NOT NULL,
    errors integer NOT NULL,
    full_fetches character varying(255)
);


--
-- Name: oparlUpdateRuns_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public."oparlUpdateRuns_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: oparlUpdateRuns_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public."oparlUpdateRuns_id_seq" OWNED BY public."oparlUpdateRuns".id;


--
-- Name: tag_assignments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.tag_assignments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: tag_assignments_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.tag_assignments_id_seq OWNED BY public.tag_assignments.id;


--
-- Name: test_kgmix; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.test_kgmix (
    sid integer NOT NULL,
    "oparlKey" character varying(500)
);


--
-- Name: test_kgmix_sid_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.test_kgmix_sid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_kgmix_sid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.test_kgmix_sid_seq OWNED BY public.test_kgmix.sid;


--
-- Name: test_kgmix_tags; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.test_kgmix_tags (
    id integer NOT NULL,
    tag character varying(255) NOT NULL
);


--
-- Name: test_kgmix_tags_assoc; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.test_kgmix_tags_assoc (
    id integer NOT NULL,
    tag_id integer NOT NULL,
    oparl_key character varying(500) NOT NULL,
    scheme character varying(64),
    source character varying(32),
    confidence double precision DEFAULT '1'::double precision NOT NULL
);


--
-- Name: test_kgmix_tags_assoc_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.test_kgmix_tags_assoc_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_kgmix_tags_assoc_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.test_kgmix_tags_assoc_id_seq OWNED BY public.test_kgmix_tags_assoc.id;


--
-- Name: test_kgmix_tags_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.test_kgmix_tags_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_kgmix_tags_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.test_kgmix_tags_id_seq OWNED BY public.test_kgmix_tags.id;


--
-- Name: test_store_items_tags; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.test_store_items_tags (
    id integer NOT NULL,
    tag character varying(255) NOT NULL
);


--
-- Name: test_store_items_tags_assoc; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.test_store_items_tags_assoc (
    id integer NOT NULL,
    tag_id integer NOT NULL,
    oparl_key character varying(500) NOT NULL,
    scheme character varying(64),
    source character varying(32),
    confidence double precision DEFAULT '1'::double precision NOT NULL
);


--
-- Name: test_store_items_tags_assoc_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.test_store_items_tags_assoc_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_store_items_tags_assoc_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.test_store_items_tags_assoc_id_seq OWNED BY public.test_store_items_tags_assoc.id;


--
-- Name: test_store_items_tags_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.test_store_items_tags_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_store_items_tags_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.test_store_items_tags_id_seq OWNED BY public.test_store_items_tags.id;


--
-- Name: AgendaItem_tags; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."AgendaItem_tags" (
    id integer NOT NULL,
    tag character varying(255) NOT NULL
);


--
-- Name: AgendaItem_tags_assoc; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."AgendaItem_tags_assoc" (
    id integer NOT NULL,
    tag_id integer NOT NULL,
    oparl_key character varying(500) NOT NULL,
    scheme character varying(64),
    source character varying(32),
    confidence double precision DEFAULT '1'::double precision NOT NULL,
    updated timestamp with time zone
);


--
-- Name: AgendaItem_tags_assoc_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."AgendaItem_tags_assoc_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AgendaItem_tags_assoc_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."AgendaItem_tags_assoc_id_seq" OWNED BY tag_retired."AgendaItem_tags_assoc".id;


--
-- Name: AgendaItem_tags_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."AgendaItem_tags_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: AgendaItem_tags_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."AgendaItem_tags_id_seq" OWNED BY tag_retired."AgendaItem_tags".id;


--
-- Name: File_tags; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."File_tags" (
    id integer NOT NULL,
    tag character varying(255) NOT NULL
);


--
-- Name: File_tags_assoc; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."File_tags_assoc" (
    id integer NOT NULL,
    tag_id integer NOT NULL,
    oparl_key character varying(500) NOT NULL,
    scheme character varying(64),
    source character varying(32),
    confidence double precision DEFAULT '1'::double precision NOT NULL,
    updated timestamp with time zone
);


--
-- Name: File_tags_assoc_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."File_tags_assoc_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: File_tags_assoc_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."File_tags_assoc_id_seq" OWNED BY tag_retired."File_tags_assoc".id;


--
-- Name: File_tags_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."File_tags_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: File_tags_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."File_tags_id_seq" OWNED BY tag_retired."File_tags".id;


--
-- Name: Paper_tags; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."Paper_tags" (
    id integer NOT NULL,
    tag character varying(255) NOT NULL
);


--
-- Name: Paper_tags_assoc; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired."Paper_tags_assoc" (
    id integer NOT NULL,
    tag_id integer NOT NULL,
    oparl_key character varying(500) NOT NULL,
    scheme character varying(64),
    source character varying(32),
    confidence double precision DEFAULT '1'::double precision NOT NULL,
    updated timestamp with time zone
);


--
-- Name: Paper_tags_assoc_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."Paper_tags_assoc_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Paper_tags_assoc_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."Paper_tags_assoc_id_seq" OWNED BY tag_retired."Paper_tags_assoc".id;


--
-- Name: Paper_tags_id_seq; Type: SEQUENCE; Schema: tag_retired; Owner: -
--

CREATE SEQUENCE tag_retired."Paper_tags_id_seq"
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: Paper_tags_id_seq; Type: SEQUENCE OWNED BY; Schema: tag_retired; Owner: -
--

ALTER SEQUENCE tag_retired."Paper_tags_id_seq" OWNED BY tag_retired."Paper_tags".id;


--
-- Name: kg_doc_qualifiers; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired.kg_doc_qualifiers (
    file_sid integer NOT NULL,
    tag character varying(255) NOT NULL,
    qualifier character varying(255) NOT NULL,
    confidence real NOT NULL,
    provenance character varying(32) DEFAULT 'sysone'::character varying NOT NULL
);


--
-- Name: kg_qualifiers; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired.kg_qualifiers (
    tag character varying(255) NOT NULL,
    qualifier character varying(255) NOT NULL,
    description text NOT NULL
);


--
-- Name: kg_tags; Type: TABLE; Schema: tag_retired; Owner: -
--

CREATE TABLE tag_retired.kg_tags (
    tag character varying(255) NOT NULL,
    description text NOT NULL,
    active boolean DEFAULT true NOT NULL
);


--
-- Name: AgendaItem sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem" ALTER COLUMN sid SET DEFAULT nextval('public."AgendaItem_sid_seq"'::regclass);


--
-- Name: Body sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body" ALTER COLUMN sid SET DEFAULT nextval('public."Body_sid_seq"'::regclass);


--
-- Name: Consultation sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation" ALTER COLUMN sid SET DEFAULT nextval('public."Consultation_sid_seq"'::regclass);


--
-- Name: District id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."District" ALTER COLUMN id SET DEFAULT nextval('public."District_id_seq"'::regclass);


--
-- Name: Districts_items_AgendaItems id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Districts_items_AgendaItems" ALTER COLUMN id SET DEFAULT nextval('public."Districts_items_AgendaItems_id_seq"'::regclass);


--
-- Name: Districts_items_Files id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Districts_items_Files" ALTER COLUMN id SET DEFAULT nextval('public."Districts_items_Files_id_seq"'::regclass);


--
-- Name: File sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File" ALTER COLUMN sid SET DEFAULT nextval('public."File_sid_seq"'::regclass);


--
-- Name: LegislativeTerm sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm" ALTER COLUMN sid SET DEFAULT nextval('public."LegislativeTerm_sid_seq"'::regclass);


--
-- Name: Location sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Location" ALTER COLUMN sid SET DEFAULT nextval('public."Location_sid_seq"'::regclass);


--
-- Name: Meeting sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting" ALTER COLUMN sid SET DEFAULT nextval('public."Meeting_sid_seq"'::regclass);


--
-- Name: Membership sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership" ALTER COLUMN sid SET DEFAULT nextval('public."Membership_sid_seq"'::regclass);


--
-- Name: Organization sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization" ALTER COLUMN sid SET DEFAULT nextval('public."Organization_sid_seq"'::regclass);


--
-- Name: Paper sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper" ALTER COLUMN sid SET DEFAULT nextval('public."Paper_sid_seq"'::regclass);


--
-- Name: Person sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person" ALTER COLUMN sid SET DEFAULT nextval('public."Person_sid_seq"'::regclass);


--
-- Name: Person_meta sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person_meta" ALTER COLUMN sid SET DEFAULT nextval('public."Person_meta_sid_seq"'::regclass);


--
-- Name: Street id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Street" ALTER COLUMN id SET DEFAULT nextval('public."Street_id_seq"'::regclass);


--
-- Name: Streets_items_AgendaItems id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Streets_items_AgendaItems" ALTER COLUMN id SET DEFAULT nextval('public."Streets_items_AgendaItems_id_seq"'::regclass);


--
-- Name: Streets_items_Files id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Streets_items_Files" ALTER COLUMN id SET DEFAULT nextval('public."Streets_items_Files_id_seq"'::regclass);


--
-- Name: System sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."System" ALTER COLUMN sid SET DEFAULT nextval('public."System_sid_seq"'::regclass);


--
-- Name: contentEmbeddings id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."contentEmbeddings" ALTER COLUMN id SET DEFAULT nextval('public."contentEmbeddings_id_seq"'::regclass);


--
-- Name: kg_pairs pair_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pairs ALTER COLUMN pair_id SET DEFAULT nextval('public.kg_pairs_pair_id_seq'::regclass);


--
-- Name: kg_statements id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_statements ALTER COLUMN id SET DEFAULT nextval('public.kg_statements_id_seq'::regclass);


--
-- Name: oparlUpdateRunItems id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunItems" ALTER COLUMN id SET DEFAULT nextval('public."oparlUpdateRunItems_id_seq"'::regclass);


--
-- Name: oparlUpdateRunTypeCounts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunTypeCounts" ALTER COLUMN id SET DEFAULT nextval('public."oparlUpdateRunTypeCounts_id_seq"'::regclass);


--
-- Name: oparlUpdateRuns id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRuns" ALTER COLUMN id SET DEFAULT nextval('public."oparlUpdateRuns_id_seq"'::regclass);


--
-- Name: tag_assignments id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tag_assignments ALTER COLUMN id SET DEFAULT nextval('public.tag_assignments_id_seq'::regclass);


--
-- Name: test_kgmix sid; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix ALTER COLUMN sid SET DEFAULT nextval('public.test_kgmix_sid_seq'::regclass);


--
-- Name: test_kgmix_tags id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags ALTER COLUMN id SET DEFAULT nextval('public.test_kgmix_tags_id_seq'::regclass);


--
-- Name: test_kgmix_tags_assoc id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags_assoc ALTER COLUMN id SET DEFAULT nextval('public.test_kgmix_tags_assoc_id_seq'::regclass);


--
-- Name: test_store_items_tags id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags ALTER COLUMN id SET DEFAULT nextval('public.test_store_items_tags_id_seq'::regclass);


--
-- Name: test_store_items_tags_assoc id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags_assoc ALTER COLUMN id SET DEFAULT nextval('public.test_store_items_tags_assoc_id_seq'::regclass);


--
-- Name: AgendaItem_tags id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags" ALTER COLUMN id SET DEFAULT nextval('tag_retired."AgendaItem_tags_id_seq"'::regclass);


--
-- Name: AgendaItem_tags_assoc id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags_assoc" ALTER COLUMN id SET DEFAULT nextval('tag_retired."AgendaItem_tags_assoc_id_seq"'::regclass);


--
-- Name: File_tags id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags" ALTER COLUMN id SET DEFAULT nextval('tag_retired."File_tags_id_seq"'::regclass);


--
-- Name: File_tags_assoc id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags_assoc" ALTER COLUMN id SET DEFAULT nextval('tag_retired."File_tags_assoc_id_seq"'::regclass);


--
-- Name: Paper_tags id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags" ALTER COLUMN id SET DEFAULT nextval('tag_retired."Paper_tags_id_seq"'::regclass);


--
-- Name: Paper_tags_assoc id; Type: DEFAULT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags_assoc" ALTER COLUMN id SET DEFAULT nextval('tag_retired."Paper_tags_assoc_id_seq"'::regclass);


--
-- Name: AgendaItem__auxiliaryFile__File AgendaItem__auxiliaryFile__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__auxiliaryFile__File"
    ADD CONSTRAINT "AgendaItem__auxiliaryFile__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: AgendaItem__consultation__Consultation AgendaItem__consultation__Consultation_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__consultation__Consultation"
    ADD CONSTRAINT "AgendaItem__consultation__Consultation_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: AgendaItem__meeting__Meeting AgendaItem__meeting__Meeting_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__meeting__Meeting"
    ADD CONSTRAINT "AgendaItem__meeting__Meeting_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: AgendaItem_name_vecs AgendaItem_name_vecs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem_name_vecs"
    ADD CONSTRAINT "AgendaItem_name_vecs_pkey" PRIMARY KEY (oparl_key);


--
-- Name: AgendaItem AgendaItem_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem"
    ADD CONSTRAINT "AgendaItem_pkey" PRIMARY KEY (sid);


--
-- Name: Body__legislativeTerm__LegislativeTerm Body__legislativeTerm__LegislativeTerm_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__legislativeTerm__LegislativeTerm"
    ADD CONSTRAINT "Body__legislativeTerm__LegislativeTerm_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Body__system__System Body__system__System_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__system__System"
    ADD CONSTRAINT "Body__system__System_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Body Body_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body"
    ADD CONSTRAINT "Body_pkey" PRIMARY KEY (sid);


--
-- Name: Consultation__agendaItem__AgendaItem Consultation__agendaItem__AgendaItem_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__agendaItem__AgendaItem"
    ADD CONSTRAINT "Consultation__agendaItem__AgendaItem_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Consultation__meeting__Meeting Consultation__meeting__Meeting_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__meeting__Meeting"
    ADD CONSTRAINT "Consultation__meeting__Meeting_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Consultation__organization__Organization Consultation__organization__Organization_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__organization__Organization"
    ADD CONSTRAINT "Consultation__organization__Organization_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Consultation__paper__Paper Consultation__paper__Paper_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__paper__Paper"
    ADD CONSTRAINT "Consultation__paper__Paper_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Consultation Consultation_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation"
    ADD CONSTRAINT "Consultation_pkey" PRIMARY KEY (sid);


--
-- Name: District District_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."District"
    ADD CONSTRAINT "District_name_key" UNIQUE (name);


--
-- Name: District District_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."District"
    ADD CONSTRAINT "District_pkey" PRIMARY KEY (id);


--
-- Name: Districts_items_AgendaItems Districts_items_AgendaItems_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Districts_items_AgendaItems"
    ADD CONSTRAINT "Districts_items_AgendaItems_pkey" PRIMARY KEY (id);


--
-- Name: Districts_items_Files Districts_items_Files_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Districts_items_Files"
    ADD CONSTRAINT "Districts_items_Files_pkey" PRIMARY KEY (id);


--
-- Name: File__meeting__Meeting File__meeting__Meeting_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__meeting__Meeting"
    ADD CONSTRAINT "File__meeting__Meeting_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: File__paper__Paper File__paper__Paper_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__paper__Paper"
    ADD CONSTRAINT "File__paper__Paper_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: File_chunks File_chunks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File_chunks"
    ADD CONSTRAINT "File_chunks_pkey" PRIMARY KEY (file_sid, chunk_index);


--
-- Name: File_name_vecs File_name_vecs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File_name_vecs"
    ADD CONSTRAINT "File_name_vecs_pkey" PRIMARY KEY (oparl_key);


--
-- Name: File File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File"
    ADD CONSTRAINT "File_pkey" PRIMARY KEY (sid);


--
-- Name: LegislativeTerm__body__Body LegislativeTerm__body__Body_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm__body__Body"
    ADD CONSTRAINT "LegislativeTerm__body__Body_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: LegislativeTerm LegislativeTerm_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm"
    ADD CONSTRAINT "LegislativeTerm_pkey" PRIMARY KEY (sid);


--
-- Name: Location Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Location"
    ADD CONSTRAINT "Location_pkey" PRIMARY KEY (sid);


--
-- Name: Meeting__agendaItem__AgendaItem Meeting__agendaItem__AgendaItem_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__agendaItem__AgendaItem"
    ADD CONSTRAINT "Meeting__agendaItem__AgendaItem_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__auxiliaryFile__File Meeting__auxiliaryFile__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__auxiliaryFile__File"
    ADD CONSTRAINT "Meeting__auxiliaryFile__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__invitation__File Meeting__invitation__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__invitation__File"
    ADD CONSTRAINT "Meeting__invitation__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__location__Location Meeting__location__Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__location__Location"
    ADD CONSTRAINT "Meeting__location__Location_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__organization__Organization Meeting__organization__Organization_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__organization__Organization"
    ADD CONSTRAINT "Meeting__organization__Organization_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__resultsProtocol__File Meeting__resultsProtocol__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__resultsProtocol__File"
    ADD CONSTRAINT "Meeting__resultsProtocol__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting__verbatimProtocol__File Meeting__verbatimProtocol__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__verbatimProtocol__File"
    ADD CONSTRAINT "Meeting__verbatimProtocol__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Meeting_name_vecs Meeting_name_vecs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting_name_vecs"
    ADD CONSTRAINT "Meeting_name_vecs_pkey" PRIMARY KEY (oparl_key);


--
-- Name: Meeting Meeting_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting"
    ADD CONSTRAINT "Meeting_pkey" PRIMARY KEY (sid);


--
-- Name: Membership__organization__Organization Membership__organization__Organization_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__organization__Organization"
    ADD CONSTRAINT "Membership__organization__Organization_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Membership__person__Person Membership__person__Person_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__person__Person"
    ADD CONSTRAINT "Membership__person__Person_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Membership Membership_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership"
    ADD CONSTRAINT "Membership_pkey" PRIMARY KEY (sid);


--
-- Name: Organization__body__Body Organization__body__Body_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__body__Body"
    ADD CONSTRAINT "Organization__body__Body_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Organization__location__Location Organization__location__Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__location__Location"
    ADD CONSTRAINT "Organization__location__Location_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Organization__membership__Membership Organization__membership__Membership_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__membership__Membership"
    ADD CONSTRAINT "Organization__membership__Membership_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Organization Organization_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization"
    ADD CONSTRAINT "Organization_pkey" PRIMARY KEY (sid);


--
-- Name: Paper__auxiliaryFile__File Paper__auxiliaryFile__File_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__auxiliaryFile__File"
    ADD CONSTRAINT "Paper__auxiliaryFile__File_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__body__Body Paper__body__Body_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__body__Body"
    ADD CONSTRAINT "Paper__body__Body_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__consultation__Consultation Paper__consultation__Consultation_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__consultation__Consultation"
    ADD CONSTRAINT "Paper__consultation__Consultation_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__location__Location Paper__location__Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__location__Location"
    ADD CONSTRAINT "Paper__location__Location_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__subordinatedPaper__Paper Paper__subordinatedPaper__Paper_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__subordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__subordinatedPaper__Paper_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__superordinatedPaper__Paper Paper__superordinatedPaper__Paper_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__superordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__superordinatedPaper__Paper_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper__underDirectionOf__Organization Paper__underDirectionOf__Organization_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__underDirectionOf__Organization"
    ADD CONSTRAINT "Paper__underDirectionOf__Organization_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Paper_name_vecs Paper_name_vecs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper_name_vecs"
    ADD CONSTRAINT "Paper_name_vecs_pkey" PRIMARY KEY (oparl_key);


--
-- Name: Paper Paper_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper"
    ADD CONSTRAINT "Paper_pkey" PRIMARY KEY (sid);


--
-- Name: Person__body__Body Person__body__Body_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__body__Body"
    ADD CONSTRAINT "Person__body__Body_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Person__locationObject__Location Person__locationObject__Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__locationObject__Location"
    ADD CONSTRAINT "Person__locationObject__Location_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Person__location__Location Person__location__Location_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__location__Location"
    ADD CONSTRAINT "Person__location__Location_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Person__membership__Membership Person__membership__Membership_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__membership__Membership"
    ADD CONSTRAINT "Person__membership__Membership_pkey" PRIMARY KEY ("srcSid", "tgtSid");


--
-- Name: Person_meta Person_meta_person_sid_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person_meta"
    ADD CONSTRAINT "Person_meta_person_sid_key" UNIQUE (person_sid);


--
-- Name: Person_meta Person_meta_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person_meta"
    ADD CONSTRAINT "Person_meta_pkey" PRIMARY KEY (sid);


--
-- Name: Person Person_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person"
    ADD CONSTRAINT "Person_pkey" PRIMARY KEY (sid);


--
-- Name: Street Street_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Street"
    ADD CONSTRAINT "Street_name_key" UNIQUE (name);


--
-- Name: Street Street_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Street"
    ADD CONSTRAINT "Street_pkey" PRIMARY KEY (id);


--
-- Name: Street Street_text_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Street"
    ADD CONSTRAINT "Street_text_key" UNIQUE (text);


--
-- Name: Streets_items_AgendaItems Streets_items_AgendaItems_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Streets_items_AgendaItems"
    ADD CONSTRAINT "Streets_items_AgendaItems_pkey" PRIMARY KEY (id);


--
-- Name: Streets_items_Files Streets_items_Files_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Streets_items_Files"
    ADD CONSTRAINT "Streets_items_Files_pkey" PRIMARY KEY (id);


--
-- Name: System System_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."System"
    ADD CONSTRAINT "System_pkey" PRIMARY KEY (sid);


--
-- Name: contentEmbeddings contentEmbeddings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."contentEmbeddings"
    ADD CONSTRAINT "contentEmbeddings_pkey" PRIMARY KEY (id);


--
-- Name: fileStageStatus fileStageStatus_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."fileStageStatus"
    ADD CONSTRAINT "fileStageStatus_pkey" PRIMARY KEY ("oparlKey", stage);


--
-- Name: kg_crosschecks kg_crosschecks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_crosschecks
    ADD CONSTRAINT kg_crosschecks_pkey PRIMARY KEY (pair_id);


--
-- Name: kg_file_meta kg_file_meta_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_file_meta
    ADD CONSTRAINT kg_file_meta_pkey PRIMARY KEY (file_sid);


--
-- Name: kg_groundings kg_groundings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_groundings
    ADD CONSTRAINT kg_groundings_pkey PRIMARY KEY (pair_id);


--
-- Name: kg_ingestion_runs kg_ingestion_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_ingestion_runs
    ADD CONSTRAINT kg_ingestion_runs_pkey PRIMARY KEY (stage);


--
-- Name: kg_pair_documents kg_pair_documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_documents
    ADD CONSTRAINT kg_pair_documents_pkey PRIMARY KEY (pair_id, file_sid, role);


--
-- Name: kg_pair_links kg_pair_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_links
    ADD CONSTRAINT kg_pair_links_pkey PRIMARY KEY (prev_pair_id, next_pair_id);


--
-- Name: kg_pairs kg_pairs_paper_sid_meeting_sid_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pairs
    ADD CONSTRAINT kg_pairs_paper_sid_meeting_sid_key UNIQUE (paper_sid, meeting_sid);


--
-- Name: kg_pairs kg_pairs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pairs
    ADD CONSTRAINT kg_pairs_pkey PRIMARY KEY (pair_id);


--
-- Name: kg_statements kg_statements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_statements
    ADD CONSTRAINT kg_statements_pkey PRIMARY KEY (id);


--
-- Name: oparlUpdateRunItems oparlUpdateRunItems_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunItems"
    ADD CONSTRAINT "oparlUpdateRunItems_pkey" PRIMARY KEY (id);


--
-- Name: oparlUpdateRunTypeCounts oparlUpdateRunTypeCounts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunTypeCounts"
    ADD CONSTRAINT "oparlUpdateRunTypeCounts_pkey" PRIMARY KEY (id);


--
-- Name: oparlUpdateRuns oparlUpdateRuns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRuns"
    ADD CONSTRAINT "oparlUpdateRuns_pkey" PRIMARY KEY (id);


--
-- Name: oparlUpdateRuns oparlUpdateRuns_run_timestamp_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRuns"
    ADD CONSTRAINT "oparlUpdateRuns_run_timestamp_key" UNIQUE (run_timestamp);


--
-- Name: tag_assignments tag_assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tag_assignments
    ADD CONSTRAINT tag_assignments_pkey PRIMARY KEY (id);


--
-- Name: tag_assignments tag_assignments_uid_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tag_assignments
    ADD CONSTRAINT tag_assignments_uid_key UNIQUE (uid);


--
-- Name: tag_concept_labels tag_concept_labels_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tag_concept_labels
    ADD CONSTRAINT tag_concept_labels_pkey PRIMARY KEY (uri);


--
-- Name: test_kgmix test_kgmix_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix
    ADD CONSTRAINT test_kgmix_pkey PRIMARY KEY (sid);


--
-- Name: test_kgmix_tags_assoc test_kgmix_tags_assoc_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags_assoc
    ADD CONSTRAINT test_kgmix_tags_assoc_pkey PRIMARY KEY (id);


--
-- Name: test_kgmix_tags test_kgmix_tags_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags
    ADD CONSTRAINT test_kgmix_tags_pkey PRIMARY KEY (id);


--
-- Name: test_kgmix_tags test_kgmix_tags_tag_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags
    ADD CONSTRAINT test_kgmix_tags_tag_key UNIQUE (tag);


--
-- Name: test_store_items_tags_assoc test_store_items_tags_assoc_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags_assoc
    ADD CONSTRAINT test_store_items_tags_assoc_pkey PRIMARY KEY (id);


--
-- Name: test_store_items_tags test_store_items_tags_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags
    ADD CONSTRAINT test_store_items_tags_pkey PRIMARY KEY (id);


--
-- Name: test_store_items_tags test_store_items_tags_tag_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags
    ADD CONSTRAINT test_store_items_tags_tag_key UNIQUE (tag);


--
-- Name: oparlUpdateRunItems uq_run_item_oparl_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunItems"
    ADD CONSTRAINT uq_run_item_oparl_id UNIQUE (run_id, oparl_id);


--
-- Name: oparlUpdateRunTypeCounts uq_run_type_counts; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunTypeCounts"
    ADD CONSTRAINT uq_run_type_counts UNIQUE (run_id, element_type);


--
-- Name: AgendaItem_tags_assoc AgendaItem_tags_assoc_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags_assoc"
    ADD CONSTRAINT "AgendaItem_tags_assoc_pkey" PRIMARY KEY (id);


--
-- Name: AgendaItem_tags AgendaItem_tags_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags"
    ADD CONSTRAINT "AgendaItem_tags_pkey" PRIMARY KEY (id);


--
-- Name: AgendaItem_tags AgendaItem_tags_tag_key; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags"
    ADD CONSTRAINT "AgendaItem_tags_tag_key" UNIQUE (tag);


--
-- Name: File_tags_assoc File_tags_assoc_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags_assoc"
    ADD CONSTRAINT "File_tags_assoc_pkey" PRIMARY KEY (id);


--
-- Name: File_tags File_tags_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags"
    ADD CONSTRAINT "File_tags_pkey" PRIMARY KEY (id);


--
-- Name: File_tags File_tags_tag_key; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags"
    ADD CONSTRAINT "File_tags_tag_key" UNIQUE (tag);


--
-- Name: Paper_tags_assoc Paper_tags_assoc_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags_assoc"
    ADD CONSTRAINT "Paper_tags_assoc_pkey" PRIMARY KEY (id);


--
-- Name: Paper_tags Paper_tags_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags"
    ADD CONSTRAINT "Paper_tags_pkey" PRIMARY KEY (id);


--
-- Name: Paper_tags Paper_tags_tag_key; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags"
    ADD CONSTRAINT "Paper_tags_tag_key" UNIQUE (tag);


--
-- Name: kg_doc_qualifiers kg_doc_qualifiers_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_doc_qualifiers
    ADD CONSTRAINT kg_doc_qualifiers_pkey PRIMARY KEY (file_sid, tag, qualifier);


--
-- Name: kg_qualifiers kg_qualifiers_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_qualifiers
    ADD CONSTRAINT kg_qualifiers_pkey PRIMARY KEY (tag, qualifier);


--
-- Name: kg_tags kg_tags_pkey; Type: CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_tags
    ADD CONSTRAINT kg_tags_pkey PRIMARY KEY (tag);


--
-- Name: idx_agendaitem_name_trgm; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_agendaitem_name_trgm ON public."AgendaItem" USING gin (name public.gin_trgm_ops);


--
-- Name: idx_contentemb_hnsw; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_contentemb_hnsw ON public."contentEmbeddings" USING hnsw (value public.vector_cosine_ops) WITH (m='16', ef_construction='64');


--
-- Name: idx_file_name_trgm; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_name_trgm ON public."File" USING gin (name public.gin_trgm_ops);


--
-- Name: idx_file_paper_tgt_sid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_file_paper_tgt_sid ON public."File__paper__Paper" USING btree ("tgtSid");


--
-- Name: idx_filechunks_text_tsv; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_filechunks_text_tsv ON public."File_chunks" USING gin (text_tsv);


--
-- Name: idx_meeting_name_trgm; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_meeting_name_trgm ON public."Meeting" USING gin (name public.gin_trgm_ops);


--
-- Name: idx_paper_aux_file_tgt_sid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_paper_aux_file_tgt_sid ON public."Paper__auxiliaryFile__File" USING btree ("tgtSid");


--
-- Name: idx_paper_name_trgm; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_paper_name_trgm ON public."Paper" USING gin (name public.gin_trgm_ops);


--
-- Name: idx_paper_papertype; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_paper_papertype ON public."Paper" USING btree (papertype);


--
-- Name: ix_AgendaItem_consultationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_AgendaItem_consultationSid" ON public."AgendaItem" USING btree ("consultationSid");


--
-- Name: ix_AgendaItem_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_AgendaItem_id" ON public."AgendaItem" USING btree (id);


--
-- Name: ix_AgendaItem_meetingSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_AgendaItem_meetingSid" ON public."AgendaItem" USING btree ("meetingSid");


--
-- Name: ix_AgendaItem_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_AgendaItem_oparlId" ON public."AgendaItem" USING btree ("oparlId");


--
-- Name: ix_AgendaItem_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_AgendaItem_oparlKey" ON public."AgendaItem" USING btree ("oparlKey");


--
-- Name: ix_Body_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Body_id" ON public."Body" USING btree (id);


--
-- Name: ix_Body_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Body_oparlId" ON public."Body" USING btree ("oparlId");


--
-- Name: ix_Body_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Body_oparlKey" ON public."Body" USING btree ("oparlKey");


--
-- Name: ix_Body_systemSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Body_systemSid" ON public."Body" USING btree ("systemSid");


--
-- Name: ix_Consultation_agendaItemSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Consultation_agendaItemSid" ON public."Consultation" USING btree ("agendaItemSid");


--
-- Name: ix_Consultation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Consultation_id" ON public."Consultation" USING btree (id);


--
-- Name: ix_Consultation_meetingSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Consultation_meetingSid" ON public."Consultation" USING btree ("meetingSid");


--
-- Name: ix_Consultation_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Consultation_oparlId" ON public."Consultation" USING btree ("oparlId");


--
-- Name: ix_Consultation_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Consultation_oparlKey" ON public."Consultation" USING btree ("oparlKey");


--
-- Name: ix_Consultation_paperSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Consultation_paperSid" ON public."Consultation" USING btree ("paperSid");


--
-- Name: ix_File_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_File_id" ON public."File" USING btree (id);


--
-- Name: ix_File_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_File_oparlId" ON public."File" USING btree ("oparlId");


--
-- Name: ix_File_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_File_oparlKey" ON public."File" USING btree ("oparlKey");


--
-- Name: ix_LegislativeTerm_bodySid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_LegislativeTerm_bodySid" ON public."LegislativeTerm" USING btree ("bodySid");


--
-- Name: ix_LegislativeTerm_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_LegislativeTerm_id" ON public."LegislativeTerm" USING btree (id);


--
-- Name: ix_LegislativeTerm_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_LegislativeTerm_oparlId" ON public."LegislativeTerm" USING btree ("oparlId");


--
-- Name: ix_LegislativeTerm_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_LegislativeTerm_oparlKey" ON public."LegislativeTerm" USING btree ("oparlKey");


--
-- Name: ix_Location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Location_id" ON public."Location" USING btree (id);


--
-- Name: ix_Location_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Location_oparlId" ON public."Location" USING btree ("oparlId");


--
-- Name: ix_Location_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Location_oparlKey" ON public."Location" USING btree ("oparlKey");


--
-- Name: ix_Meeting_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_id" ON public."Meeting" USING btree (id);


--
-- Name: ix_Meeting_invitationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_invitationSid" ON public."Meeting" USING btree ("invitationSid");


--
-- Name: ix_Meeting_locationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_locationSid" ON public."Meeting" USING btree ("locationSid");


--
-- Name: ix_Meeting_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Meeting_oparlId" ON public."Meeting" USING btree ("oparlId");


--
-- Name: ix_Meeting_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_oparlKey" ON public."Meeting" USING btree ("oparlKey");


--
-- Name: ix_Meeting_resultsProtocolSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_resultsProtocolSid" ON public."Meeting" USING btree ("resultsProtocolSid");


--
-- Name: ix_Meeting_verbatimProtocolSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Meeting_verbatimProtocolSid" ON public."Meeting" USING btree ("verbatimProtocolSid");


--
-- Name: ix_Membership_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Membership_id" ON public."Membership" USING btree (id);


--
-- Name: ix_Membership_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Membership_oparlId" ON public."Membership" USING btree ("oparlId");


--
-- Name: ix_Membership_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Membership_oparlKey" ON public."Membership" USING btree ("oparlKey");


--
-- Name: ix_Membership_organizationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Membership_organizationSid" ON public."Membership" USING btree ("organizationSid");


--
-- Name: ix_Membership_personSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Membership_personSid" ON public."Membership" USING btree ("personSid");


--
-- Name: ix_Organization_bodySid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Organization_bodySid" ON public."Organization" USING btree ("bodySid");


--
-- Name: ix_Organization_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Organization_id" ON public."Organization" USING btree (id);


--
-- Name: ix_Organization_locationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Organization_locationSid" ON public."Organization" USING btree ("locationSid");


--
-- Name: ix_Organization_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Organization_oparlId" ON public."Organization" USING btree ("oparlId");


--
-- Name: ix_Organization_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Organization_oparlKey" ON public."Organization" USING btree ("oparlKey");


--
-- Name: ix_Paper_bodySid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Paper_bodySid" ON public."Paper" USING btree ("bodySid");


--
-- Name: ix_Paper_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Paper_id" ON public."Paper" USING btree (id);


--
-- Name: ix_Paper_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Paper_oparlId" ON public."Paper" USING btree ("oparlId");


--
-- Name: ix_Paper_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Paper_oparlKey" ON public."Paper" USING btree ("oparlKey");


--
-- Name: ix_Person_bodySid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Person_bodySid" ON public."Person" USING btree ("bodySid");


--
-- Name: ix_Person_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Person_id" ON public."Person" USING btree (id);


--
-- Name: ix_Person_locationObjectSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Person_locationObjectSid" ON public."Person" USING btree ("locationObjectSid");


--
-- Name: ix_Person_locationSid; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Person_locationSid" ON public."Person" USING btree ("locationSid");


--
-- Name: ix_Person_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_Person_oparlId" ON public."Person" USING btree ("oparlId");


--
-- Name: ix_Person_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_Person_oparlKey" ON public."Person" USING btree ("oparlKey");


--
-- Name: ix_System_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_System_id" ON public."System" USING btree (id);


--
-- Name: ix_System_oparlId; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX "ix_System_oparlId" ON public."System" USING btree ("oparlId");


--
-- Name: ix_System_oparlKey; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_System_oparlKey" ON public."System" USING btree ("oparlKey");


--
-- Name: ix_oparlUpdateRunItems_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_oparlUpdateRunItems_run_id" ON public."oparlUpdateRunItems" USING btree (run_id);


--
-- Name: ix_oparlUpdateRunTypeCounts_run_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX "ix_oparlUpdateRunTypeCounts_run_id" ON public."oparlUpdateRunTypeCounts" USING btree (run_id);


--
-- Name: kg_statements_uq; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX kg_statements_uq ON public.kg_statements USING btree (pair_id, stage, COALESCE(doc_sid, 0));


--
-- Name: uq_district_agendaitem; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_district_agendaitem ON public."Districts_items_AgendaItems" USING btree (district_id, agendaitem_id);


--
-- Name: uq_embedding_key_chunk; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_embedding_key_chunk ON public."contentEmbeddings" USING btree ("oparlKey", chunk_index);


--
-- Name: uq_street_agendaitem; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_street_agendaitem ON public."Streets_items_AgendaItems" USING btree (street_id, agendaitem_id);


--
-- Name: uq_tag_assignments_row; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_tag_assignments_row ON public.tag_assignments USING btree (from_uid, reltype, concept_uri, scheme_uri);


--
-- Name: agendaitem_tags_assoc_uq; Type: INDEX; Schema: tag_retired; Owner: -
--

CREATE UNIQUE INDEX agendaitem_tags_assoc_uq ON tag_retired."AgendaItem_tags_assoc" USING btree (oparl_key, tag_id, scheme) WHERE (scheme IS NOT NULL);


--
-- Name: file_tags_assoc_uq; Type: INDEX; Schema: tag_retired; Owner: -
--

CREATE UNIQUE INDEX file_tags_assoc_uq ON tag_retired."File_tags_assoc" USING btree (oparl_key, tag_id, scheme) WHERE (scheme IS NOT NULL);


--
-- Name: paper_tags_assoc_uq; Type: INDEX; Schema: tag_retired; Owner: -
--

CREATE UNIQUE INDEX paper_tags_assoc_uq ON tag_retired."Paper_tags_assoc" USING btree (oparl_key, tag_id, scheme) WHERE (scheme IS NOT NULL);


--
-- Name: AgendaItem__auxiliaryFile__File AgendaItem__auxiliaryFile__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__auxiliaryFile__File"
    ADD CONSTRAINT "AgendaItem__auxiliaryFile__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: AgendaItem__auxiliaryFile__File AgendaItem__auxiliaryFile__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__auxiliaryFile__File"
    ADD CONSTRAINT "AgendaItem__auxiliaryFile__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: AgendaItem__consultation__Consultation AgendaItem__consultation__Consultation_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__consultation__Consultation"
    ADD CONSTRAINT "AgendaItem__consultation__Consultation_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: AgendaItem__consultation__Consultation AgendaItem__consultation__Consultation_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__consultation__Consultation"
    ADD CONSTRAINT "AgendaItem__consultation__Consultation_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Consultation"(sid);


--
-- Name: AgendaItem__meeting__Meeting AgendaItem__meeting__Meeting_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__meeting__Meeting"
    ADD CONSTRAINT "AgendaItem__meeting__Meeting_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: AgendaItem__meeting__Meeting AgendaItem__meeting__Meeting_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem__meeting__Meeting"
    ADD CONSTRAINT "AgendaItem__meeting__Meeting_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Meeting"(sid);


--
-- Name: AgendaItem AgendaItem_consultationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem"
    ADD CONSTRAINT "AgendaItem_consultationSid_fkey" FOREIGN KEY ("consultationSid") REFERENCES public."Consultation"(sid);


--
-- Name: AgendaItem AgendaItem_meetingSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."AgendaItem"
    ADD CONSTRAINT "AgendaItem_meetingSid_fkey" FOREIGN KEY ("meetingSid") REFERENCES public."Meeting"(sid);


--
-- Name: Body__legislativeTerm__LegislativeTerm Body__legislativeTerm__LegislativeTerm_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__legislativeTerm__LegislativeTerm"
    ADD CONSTRAINT "Body__legislativeTerm__LegislativeTerm_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Body"(sid);


--
-- Name: Body__legislativeTerm__LegislativeTerm Body__legislativeTerm__LegislativeTerm_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__legislativeTerm__LegislativeTerm"
    ADD CONSTRAINT "Body__legislativeTerm__LegislativeTerm_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."LegislativeTerm"(sid);


--
-- Name: Body__system__System Body__system__System_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__system__System"
    ADD CONSTRAINT "Body__system__System_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Body"(sid);


--
-- Name: Body__system__System Body__system__System_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body__system__System"
    ADD CONSTRAINT "Body__system__System_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."System"(sid);


--
-- Name: Body Body_systemSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Body"
    ADD CONSTRAINT "Body_systemSid_fkey" FOREIGN KEY ("systemSid") REFERENCES public."System"(sid);


--
-- Name: Consultation__agendaItem__AgendaItem Consultation__agendaItem__AgendaItem_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__agendaItem__AgendaItem"
    ADD CONSTRAINT "Consultation__agendaItem__AgendaItem_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Consultation"(sid);


--
-- Name: Consultation__agendaItem__AgendaItem Consultation__agendaItem__AgendaItem_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__agendaItem__AgendaItem"
    ADD CONSTRAINT "Consultation__agendaItem__AgendaItem_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: Consultation__meeting__Meeting Consultation__meeting__Meeting_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__meeting__Meeting"
    ADD CONSTRAINT "Consultation__meeting__Meeting_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Consultation"(sid);


--
-- Name: Consultation__meeting__Meeting Consultation__meeting__Meeting_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__meeting__Meeting"
    ADD CONSTRAINT "Consultation__meeting__Meeting_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Meeting"(sid);


--
-- Name: Consultation__organization__Organization Consultation__organization__Organization_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__organization__Organization"
    ADD CONSTRAINT "Consultation__organization__Organization_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Consultation"(sid);


--
-- Name: Consultation__organization__Organization Consultation__organization__Organization_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__organization__Organization"
    ADD CONSTRAINT "Consultation__organization__Organization_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Organization"(sid);


--
-- Name: Consultation__paper__Paper Consultation__paper__Paper_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__paper__Paper"
    ADD CONSTRAINT "Consultation__paper__Paper_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Consultation"(sid);


--
-- Name: Consultation__paper__Paper Consultation__paper__Paper_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation__paper__Paper"
    ADD CONSTRAINT "Consultation__paper__Paper_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Paper"(sid);


--
-- Name: Consultation Consultation_agendaItemSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation"
    ADD CONSTRAINT "Consultation_agendaItemSid_fkey" FOREIGN KEY ("agendaItemSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: Consultation Consultation_meetingSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation"
    ADD CONSTRAINT "Consultation_meetingSid_fkey" FOREIGN KEY ("meetingSid") REFERENCES public."Meeting"(sid);


--
-- Name: Consultation Consultation_paperSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Consultation"
    ADD CONSTRAINT "Consultation_paperSid_fkey" FOREIGN KEY ("paperSid") REFERENCES public."Paper"(sid);


--
-- Name: File__meeting__Meeting File__meeting__Meeting_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__meeting__Meeting"
    ADD CONSTRAINT "File__meeting__Meeting_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."File"(sid);


--
-- Name: File__meeting__Meeting File__meeting__Meeting_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__meeting__Meeting"
    ADD CONSTRAINT "File__meeting__Meeting_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Meeting"(sid);


--
-- Name: File__paper__Paper File__paper__Paper_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__paper__Paper"
    ADD CONSTRAINT "File__paper__Paper_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."File"(sid);


--
-- Name: File__paper__Paper File__paper__Paper_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."File__paper__Paper"
    ADD CONSTRAINT "File__paper__Paper_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Paper"(sid);


--
-- Name: LegislativeTerm__body__Body LegislativeTerm__body__Body_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm__body__Body"
    ADD CONSTRAINT "LegislativeTerm__body__Body_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."LegislativeTerm"(sid);


--
-- Name: LegislativeTerm__body__Body LegislativeTerm__body__Body_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm__body__Body"
    ADD CONSTRAINT "LegislativeTerm__body__Body_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Body"(sid);


--
-- Name: LegislativeTerm LegislativeTerm_bodySid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."LegislativeTerm"
    ADD CONSTRAINT "LegislativeTerm_bodySid_fkey" FOREIGN KEY ("bodySid") REFERENCES public."Body"(sid);


--
-- Name: Meeting__agendaItem__AgendaItem Meeting__agendaItem__AgendaItem_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__agendaItem__AgendaItem"
    ADD CONSTRAINT "Meeting__agendaItem__AgendaItem_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__agendaItem__AgendaItem Meeting__agendaItem__AgendaItem_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__agendaItem__AgendaItem"
    ADD CONSTRAINT "Meeting__agendaItem__AgendaItem_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."AgendaItem"(sid);


--
-- Name: Meeting__auxiliaryFile__File Meeting__auxiliaryFile__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__auxiliaryFile__File"
    ADD CONSTRAINT "Meeting__auxiliaryFile__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__auxiliaryFile__File Meeting__auxiliaryFile__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__auxiliaryFile__File"
    ADD CONSTRAINT "Meeting__auxiliaryFile__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: Meeting__invitation__File Meeting__invitation__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__invitation__File"
    ADD CONSTRAINT "Meeting__invitation__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__invitation__File Meeting__invitation__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__invitation__File"
    ADD CONSTRAINT "Meeting__invitation__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: Meeting__location__Location Meeting__location__Location_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__location__Location"
    ADD CONSTRAINT "Meeting__location__Location_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__location__Location Meeting__location__Location_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__location__Location"
    ADD CONSTRAINT "Meeting__location__Location_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Location"(sid);


--
-- Name: Meeting__organization__Organization Meeting__organization__Organization_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__organization__Organization"
    ADD CONSTRAINT "Meeting__organization__Organization_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__organization__Organization Meeting__organization__Organization_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__organization__Organization"
    ADD CONSTRAINT "Meeting__organization__Organization_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Organization"(sid);


--
-- Name: Meeting__resultsProtocol__File Meeting__resultsProtocol__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__resultsProtocol__File"
    ADD CONSTRAINT "Meeting__resultsProtocol__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__resultsProtocol__File Meeting__resultsProtocol__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__resultsProtocol__File"
    ADD CONSTRAINT "Meeting__resultsProtocol__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: Meeting__verbatimProtocol__File Meeting__verbatimProtocol__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__verbatimProtocol__File"
    ADD CONSTRAINT "Meeting__verbatimProtocol__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Meeting"(sid);


--
-- Name: Meeting__verbatimProtocol__File Meeting__verbatimProtocol__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting__verbatimProtocol__File"
    ADD CONSTRAINT "Meeting__verbatimProtocol__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: Meeting Meeting_invitationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting"
    ADD CONSTRAINT "Meeting_invitationSid_fkey" FOREIGN KEY ("invitationSid") REFERENCES public."File"(sid);


--
-- Name: Meeting Meeting_locationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting"
    ADD CONSTRAINT "Meeting_locationSid_fkey" FOREIGN KEY ("locationSid") REFERENCES public."Location"(sid);


--
-- Name: Meeting Meeting_resultsProtocolSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting"
    ADD CONSTRAINT "Meeting_resultsProtocolSid_fkey" FOREIGN KEY ("resultsProtocolSid") REFERENCES public."File"(sid);


--
-- Name: Meeting Meeting_verbatimProtocolSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Meeting"
    ADD CONSTRAINT "Meeting_verbatimProtocolSid_fkey" FOREIGN KEY ("verbatimProtocolSid") REFERENCES public."File"(sid);


--
-- Name: Membership__organization__Organization Membership__organization__Organization_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__organization__Organization"
    ADD CONSTRAINT "Membership__organization__Organization_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Membership"(sid);


--
-- Name: Membership__organization__Organization Membership__organization__Organization_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__organization__Organization"
    ADD CONSTRAINT "Membership__organization__Organization_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Organization"(sid);


--
-- Name: Membership__person__Person Membership__person__Person_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__person__Person"
    ADD CONSTRAINT "Membership__person__Person_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Membership"(sid);


--
-- Name: Membership__person__Person Membership__person__Person_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership__person__Person"
    ADD CONSTRAINT "Membership__person__Person_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Person"(sid);


--
-- Name: Membership Membership_organizationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership"
    ADD CONSTRAINT "Membership_organizationSid_fkey" FOREIGN KEY ("organizationSid") REFERENCES public."Organization"(sid);


--
-- Name: Membership Membership_personSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Membership"
    ADD CONSTRAINT "Membership_personSid_fkey" FOREIGN KEY ("personSid") REFERENCES public."Person"(sid);


--
-- Name: Organization__body__Body Organization__body__Body_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__body__Body"
    ADD CONSTRAINT "Organization__body__Body_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Organization"(sid);


--
-- Name: Organization__body__Body Organization__body__Body_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__body__Body"
    ADD CONSTRAINT "Organization__body__Body_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Body"(sid);


--
-- Name: Organization__location__Location Organization__location__Location_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__location__Location"
    ADD CONSTRAINT "Organization__location__Location_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Organization"(sid);


--
-- Name: Organization__location__Location Organization__location__Location_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__location__Location"
    ADD CONSTRAINT "Organization__location__Location_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Location"(sid);


--
-- Name: Organization__membership__Membership Organization__membership__Membership_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__membership__Membership"
    ADD CONSTRAINT "Organization__membership__Membership_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Organization"(sid);


--
-- Name: Organization__membership__Membership Organization__membership__Membership_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization__membership__Membership"
    ADD CONSTRAINT "Organization__membership__Membership_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Membership"(sid);


--
-- Name: Organization Organization_bodySid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization"
    ADD CONSTRAINT "Organization_bodySid_fkey" FOREIGN KEY ("bodySid") REFERENCES public."Body"(sid);


--
-- Name: Organization Organization_locationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Organization"
    ADD CONSTRAINT "Organization_locationSid_fkey" FOREIGN KEY ("locationSid") REFERENCES public."Location"(sid);


--
-- Name: Paper__auxiliaryFile__File Paper__auxiliaryFile__File_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__auxiliaryFile__File"
    ADD CONSTRAINT "Paper__auxiliaryFile__File_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__auxiliaryFile__File Paper__auxiliaryFile__File_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__auxiliaryFile__File"
    ADD CONSTRAINT "Paper__auxiliaryFile__File_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."File"(sid);


--
-- Name: Paper__body__Body Paper__body__Body_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__body__Body"
    ADD CONSTRAINT "Paper__body__Body_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__body__Body Paper__body__Body_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__body__Body"
    ADD CONSTRAINT "Paper__body__Body_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Body"(sid);


--
-- Name: Paper__consultation__Consultation Paper__consultation__Consultation_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__consultation__Consultation"
    ADD CONSTRAINT "Paper__consultation__Consultation_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__consultation__Consultation Paper__consultation__Consultation_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__consultation__Consultation"
    ADD CONSTRAINT "Paper__consultation__Consultation_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Consultation"(sid);


--
-- Name: Paper__location__Location Paper__location__Location_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__location__Location"
    ADD CONSTRAINT "Paper__location__Location_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__location__Location Paper__location__Location_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__location__Location"
    ADD CONSTRAINT "Paper__location__Location_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Location"(sid);


--
-- Name: Paper__subordinatedPaper__Paper Paper__subordinatedPaper__Paper_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__subordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__subordinatedPaper__Paper_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__subordinatedPaper__Paper Paper__subordinatedPaper__Paper_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__subordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__subordinatedPaper__Paper_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__superordinatedPaper__Paper Paper__superordinatedPaper__Paper_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__superordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__superordinatedPaper__Paper_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__superordinatedPaper__Paper Paper__superordinatedPaper__Paper_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__superordinatedPaper__Paper"
    ADD CONSTRAINT "Paper__superordinatedPaper__Paper_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__underDirectionOf__Organization Paper__underDirectionOf__Organization_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__underDirectionOf__Organization"
    ADD CONSTRAINT "Paper__underDirectionOf__Organization_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Paper"(sid);


--
-- Name: Paper__underDirectionOf__Organization Paper__underDirectionOf__Organization_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper__underDirectionOf__Organization"
    ADD CONSTRAINT "Paper__underDirectionOf__Organization_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Organization"(sid);


--
-- Name: Paper Paper_bodySid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Paper"
    ADD CONSTRAINT "Paper_bodySid_fkey" FOREIGN KEY ("bodySid") REFERENCES public."Body"(sid);


--
-- Name: Person__body__Body Person__body__Body_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__body__Body"
    ADD CONSTRAINT "Person__body__Body_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Person"(sid);


--
-- Name: Person__body__Body Person__body__Body_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__body__Body"
    ADD CONSTRAINT "Person__body__Body_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Body"(sid);


--
-- Name: Person__locationObject__Location Person__locationObject__Location_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__locationObject__Location"
    ADD CONSTRAINT "Person__locationObject__Location_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Person"(sid);


--
-- Name: Person__locationObject__Location Person__locationObject__Location_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__locationObject__Location"
    ADD CONSTRAINT "Person__locationObject__Location_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Location"(sid);


--
-- Name: Person__location__Location Person__location__Location_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__location__Location"
    ADD CONSTRAINT "Person__location__Location_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Person"(sid);


--
-- Name: Person__location__Location Person__location__Location_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__location__Location"
    ADD CONSTRAINT "Person__location__Location_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Location"(sid);


--
-- Name: Person__membership__Membership Person__membership__Membership_srcSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__membership__Membership"
    ADD CONSTRAINT "Person__membership__Membership_srcSid_fkey" FOREIGN KEY ("srcSid") REFERENCES public."Person"(sid);


--
-- Name: Person__membership__Membership Person__membership__Membership_tgtSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person__membership__Membership"
    ADD CONSTRAINT "Person__membership__Membership_tgtSid_fkey" FOREIGN KEY ("tgtSid") REFERENCES public."Membership"(sid);


--
-- Name: Person Person_bodySid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person"
    ADD CONSTRAINT "Person_bodySid_fkey" FOREIGN KEY ("bodySid") REFERENCES public."Body"(sid);


--
-- Name: Person Person_locationObjectSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person"
    ADD CONSTRAINT "Person_locationObjectSid_fkey" FOREIGN KEY ("locationObjectSid") REFERENCES public."Location"(sid);


--
-- Name: Person Person_locationSid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person"
    ADD CONSTRAINT "Person_locationSid_fkey" FOREIGN KEY ("locationSid") REFERENCES public."Location"(sid);


--
-- Name: Person_meta Person_meta_person_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."Person_meta"
    ADD CONSTRAINT "Person_meta_person_sid_fkey" FOREIGN KEY (person_sid) REFERENCES public."Person"(sid) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: kg_crosschecks kg_crosschecks_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_crosschecks
    ADD CONSTRAINT kg_crosschecks_pair_id_fkey FOREIGN KEY (pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: kg_file_meta kg_file_meta_file_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_file_meta
    ADD CONSTRAINT kg_file_meta_file_sid_fkey FOREIGN KEY (file_sid) REFERENCES public."File"(sid);


--
-- Name: kg_groundings kg_groundings_file_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_groundings
    ADD CONSTRAINT kg_groundings_file_sid_fkey FOREIGN KEY (file_sid) REFERENCES public."File"(sid);


--
-- Name: kg_groundings kg_groundings_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_groundings
    ADD CONSTRAINT kg_groundings_pair_id_fkey FOREIGN KEY (pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: kg_pair_documents kg_pair_documents_file_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_documents
    ADD CONSTRAINT kg_pair_documents_file_sid_fkey FOREIGN KEY (file_sid) REFERENCES public."File"(sid);


--
-- Name: kg_pair_documents kg_pair_documents_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_documents
    ADD CONSTRAINT kg_pair_documents_pair_id_fkey FOREIGN KEY (pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: kg_pair_links kg_pair_links_next_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_links
    ADD CONSTRAINT kg_pair_links_next_pair_id_fkey FOREIGN KEY (next_pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: kg_pair_links kg_pair_links_prev_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pair_links
    ADD CONSTRAINT kg_pair_links_prev_pair_id_fkey FOREIGN KEY (prev_pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: kg_pairs kg_pairs_meeting_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pairs
    ADD CONSTRAINT kg_pairs_meeting_sid_fkey FOREIGN KEY (meeting_sid) REFERENCES public."Meeting"(sid);


--
-- Name: kg_pairs kg_pairs_paper_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_pairs
    ADD CONSTRAINT kg_pairs_paper_sid_fkey FOREIGN KEY (paper_sid) REFERENCES public."Paper"(sid);


--
-- Name: kg_statements kg_statements_doc_sid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_statements
    ADD CONSTRAINT kg_statements_doc_sid_fkey FOREIGN KEY (doc_sid) REFERENCES public."File"(sid);


--
-- Name: kg_statements kg_statements_pair_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.kg_statements
    ADD CONSTRAINT kg_statements_pair_id_fkey FOREIGN KEY (pair_id) REFERENCES public.kg_pairs(pair_id);


--
-- Name: oparlUpdateRunItems oparlUpdateRunItems_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunItems"
    ADD CONSTRAINT "oparlUpdateRunItems_run_id_fkey" FOREIGN KEY (run_id) REFERENCES public."oparlUpdateRuns"(id) ON DELETE CASCADE;


--
-- Name: oparlUpdateRunTypeCounts oparlUpdateRunTypeCounts_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public."oparlUpdateRunTypeCounts"
    ADD CONSTRAINT "oparlUpdateRunTypeCounts_run_id_fkey" FOREIGN KEY (run_id) REFERENCES public."oparlUpdateRuns"(id) ON DELETE CASCADE;


--
-- Name: test_kgmix_tags_assoc test_kgmix_tags_assoc_tag_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_kgmix_tags_assoc
    ADD CONSTRAINT test_kgmix_tags_assoc_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.test_kgmix_tags(id) ON DELETE CASCADE;


--
-- Name: test_store_items_tags_assoc test_store_items_tags_assoc_tag_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.test_store_items_tags_assoc
    ADD CONSTRAINT test_store_items_tags_assoc_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES public.test_store_items_tags(id) ON DELETE CASCADE;


--
-- Name: AgendaItem_tags_assoc AgendaItem_tags_assoc_tag_id_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."AgendaItem_tags_assoc"
    ADD CONSTRAINT "AgendaItem_tags_assoc_tag_id_fkey" FOREIGN KEY (tag_id) REFERENCES tag_retired."AgendaItem_tags"(id) ON DELETE CASCADE;


--
-- Name: File_tags_assoc File_tags_assoc_tag_id_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."File_tags_assoc"
    ADD CONSTRAINT "File_tags_assoc_tag_id_fkey" FOREIGN KEY (tag_id) REFERENCES tag_retired."File_tags"(id) ON DELETE CASCADE;


--
-- Name: Paper_tags_assoc Paper_tags_assoc_tag_id_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired."Paper_tags_assoc"
    ADD CONSTRAINT "Paper_tags_assoc_tag_id_fkey" FOREIGN KEY (tag_id) REFERENCES tag_retired."Paper_tags"(id) ON DELETE CASCADE;


--
-- Name: kg_doc_qualifiers kg_doc_qualifiers_file_sid_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_doc_qualifiers
    ADD CONSTRAINT kg_doc_qualifiers_file_sid_fkey FOREIGN KEY (file_sid) REFERENCES public."File"(sid);


--
-- Name: kg_doc_qualifiers kg_doc_qualifiers_tag_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_doc_qualifiers
    ADD CONSTRAINT kg_doc_qualifiers_tag_fkey FOREIGN KEY (tag) REFERENCES tag_retired.kg_tags(tag);


--
-- Name: kg_qualifiers kg_qualifiers_tag_fkey; Type: FK CONSTRAINT; Schema: tag_retired; Owner: -
--

ALTER TABLE ONLY tag_retired.kg_qualifiers
    ADD CONSTRAINT kg_qualifiers_tag_fkey FOREIGN KEY (tag) REFERENCES tag_retired.kg_tags(tag);


--
-- Name: Person_meta; Type: ROW SECURITY; Schema: public; Owner: -
--

ALTER TABLE public."Person_meta" ENABLE ROW LEVEL SECURITY;

--
-- Name: Person_meta personal_data_gate; Type: POLICY; Schema: public; Owner: -
--

CREATE POLICY personal_data_gate ON public."Person_meta" USING (
CASE
    WHEN (current_setting('app.access_level'::text, true) ~ '^[0-9]+$'::text) THEN ((current_setting('app.access_level'::text, true))::integer >= 900)
    ELSE false
END);


--
-- PostgreSQL database dump complete
--

\unrestrict iub075clDqDFmMxK47GokeyUXOOsxiqdI7Nlg9MeyAFX4t7Q75n7MeYaaGryEbg

