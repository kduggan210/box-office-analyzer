--
-- PostgreSQL database dump
--

-- Dumped from database version 18.3
-- Dumped by pg_dump version 18.3

-- Started on 2026-04-17 17:56:25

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

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- TOC entry 220 (class 1259 OID 16680)
-- Name: actor; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.actor (
    actorid integer NOT NULL,
    actor_name character varying(100) NOT NULL
);


ALTER TABLE public.actor OWNER TO postgres;

--
-- TOC entry 219 (class 1259 OID 16679)
-- Name: actor_actorid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.actor_actorid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.actor_actorid_seq OWNER TO postgres;

--
-- TOC entry 5107 (class 0 OID 0)
-- Dependencies: 219
-- Name: actor_actorid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.actor_actorid_seq OWNED BY public.actor.actorid;


--
-- TOC entry 230 (class 1259 OID 16775)
-- Name: analysis; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.analysis (
    movieid integer NOT NULL,
    roi numeric(10,4) NOT NULL,
    classification character varying(30) NOT NULL,
    opening_ratio numeric(10,4),
    estimated_profit numeric(15,2),
    CONSTRAINT analysis_classification_check CHECK (((classification)::text = ANY ((ARRAY['Hit'::character varying, 'Moderate Success'::character varying, 'Break-Even'::character varying, 'Flop'::character varying, 'Bomb'::character varying])::text[])))
);


ALTER TABLE public.analysis OWNER TO postgres;

--
-- TOC entry 222 (class 1259 OID 16691)
-- Name: director; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.director (
    directorid integer NOT NULL,
    director_name character varying(100) NOT NULL
);


ALTER TABLE public.director OWNER TO postgres;

--
-- TOC entry 221 (class 1259 OID 16690)
-- Name: director_directorid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.director_directorid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.director_directorid_seq OWNER TO postgres;

--
-- TOC entry 5108 (class 0 OID 0)
-- Dependencies: 221
-- Name: director_directorid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.director_directorid_seq OWNED BY public.director.directorid;


--
-- TOC entry 229 (class 1259 OID 16749)
-- Name: financial; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.financial (
    movieid integer NOT NULL,
    production_budget numeric(15,2) NOT NULL,
    marketing_budget numeric(15,2) DEFAULT 0 NOT NULL,
    domestic_gross numeric(15,2) DEFAULT 0 NOT NULL,
    international_gross numeric(15,2) DEFAULT 0 NOT NULL,
    opening_weekend numeric(15,2) DEFAULT 0 NOT NULL,
    worldwide_gross numeric(15,2) GENERATED ALWAYS AS ((domestic_gross + international_gross)) STORED,
    CONSTRAINT financial_domestic_gross_check CHECK ((domestic_gross >= (0)::numeric)),
    CONSTRAINT financial_international_gross_check CHECK ((international_gross >= (0)::numeric)),
    CONSTRAINT financial_marketing_budget_check CHECK ((marketing_budget >= (0)::numeric)),
    CONSTRAINT financial_opening_weekend_check CHECK ((opening_weekend >= (0)::numeric)),
    CONSTRAINT financial_production_budget_check CHECK ((production_budget >= (0)::numeric))
);


ALTER TABLE public.financial OWNER TO postgres;

--
-- TOC entry 226 (class 1259 OID 16713)
-- Name: genres; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.genres (
    genreid integer NOT NULL,
    genre_name character varying(50) NOT NULL
);


ALTER TABLE public.genres OWNER TO postgres;

--
-- TOC entry 225 (class 1259 OID 16712)
-- Name: genres_genreid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.genres_genreid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.genres_genreid_seq OWNER TO postgres;

--
-- TOC entry 5109 (class 0 OID 0)
-- Dependencies: 225
-- Name: genres_genreid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.genres_genreid_seq OWNED BY public.genres.genreid;


--
-- TOC entry 228 (class 1259 OID 16724)
-- Name: movie; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.movie (
    movieid integer NOT NULL,
    title character varying(200) NOT NULL,
    release_year integer NOT NULL,
    studioid integer,
    directorid integer,
    actorid integer,
    distributor_raw text,
    CONSTRAINT movie_release_year_check CHECK ((release_year >= 1888))
);


ALTER TABLE public.movie OWNER TO postgres;

--
-- TOC entry 227 (class 1259 OID 16723)
-- Name: movie_movieid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.movie_movieid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.movie_movieid_seq OWNER TO postgres;

--
-- TOC entry 5110 (class 0 OID 0)
-- Dependencies: 227
-- Name: movie_movieid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.movie_movieid_seq OWNED BY public.movie.movieid;


--
-- TOC entry 233 (class 1259 OID 16805)
-- Name: moviesgenres; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.moviesgenres (
    movieid integer NOT NULL,
    genreid integer NOT NULL
);


ALTER TABLE public.moviesgenres OWNER TO postgres;

--
-- TOC entry 232 (class 1259 OID 16790)
-- Name: revsplit; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.revsplit (
    splitid integer NOT NULL,
    region character varying(50) NOT NULL,
    studio_share numeric(4,2) NOT NULL,
    theater_share numeric(4,2) NOT NULL,
    CONSTRAINT revsplit_studio_share_check CHECK (((studio_share >= (0)::numeric) AND (studio_share <= (1)::numeric))),
    CONSTRAINT revsplit_theater_share_check CHECK (((theater_share >= (0)::numeric) AND (theater_share <= (1)::numeric))),
    CONSTRAINT revsplit_total_check CHECK ((round((studio_share + theater_share), 2) = 1.00))
);


ALTER TABLE public.revsplit OWNER TO postgres;

--
-- TOC entry 231 (class 1259 OID 16789)
-- Name: revsplit_splitid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.revsplit_splitid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.revsplit_splitid_seq OWNER TO postgres;

--
-- TOC entry 5111 (class 0 OID 0)
-- Dependencies: 231
-- Name: revsplit_splitid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.revsplit_splitid_seq OWNED BY public.revsplit.splitid;


--
-- TOC entry 224 (class 1259 OID 16702)
-- Name: studio; Type: TABLE; Schema: public; Owner: postgres
--

CREATE TABLE public.studio (
    studioid integer NOT NULL,
    studio_name character varying(100) NOT NULL
);


ALTER TABLE public.studio OWNER TO postgres;

--
-- TOC entry 223 (class 1259 OID 16701)
-- Name: studio_studioid_seq; Type: SEQUENCE; Schema: public; Owner: postgres
--

CREATE SEQUENCE public.studio_studioid_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE public.studio_studioid_seq OWNER TO postgres;

--
-- TOC entry 5112 (class 0 OID 0)
-- Dependencies: 223
-- Name: studio_studioid_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: postgres
--

ALTER SEQUENCE public.studio_studioid_seq OWNED BY public.studio.studioid;


--
-- TOC entry 4893 (class 2604 OID 16683)
-- Name: actor actorid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.actor ALTER COLUMN actorid SET DEFAULT nextval('public.actor_actorid_seq'::regclass);


--
-- TOC entry 4894 (class 2604 OID 16694)
-- Name: director directorid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.director ALTER COLUMN directorid SET DEFAULT nextval('public.director_directorid_seq'::regclass);


--
-- TOC entry 4896 (class 2604 OID 16716)
-- Name: genres genreid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.genres ALTER COLUMN genreid SET DEFAULT nextval('public.genres_genreid_seq'::regclass);


--
-- TOC entry 4897 (class 2604 OID 16727)
-- Name: movie movieid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie ALTER COLUMN movieid SET DEFAULT nextval('public.movie_movieid_seq'::regclass);


--
-- TOC entry 4903 (class 2604 OID 16793)
-- Name: revsplit splitid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.revsplit ALTER COLUMN splitid SET DEFAULT nextval('public.revsplit_splitid_seq'::regclass);


--
-- TOC entry 4895 (class 2604 OID 16705)
-- Name: studio studioid; Type: DEFAULT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.studio ALTER COLUMN studioid SET DEFAULT nextval('public.studio_studioid_seq'::regclass);


--
-- TOC entry 4915 (class 2606 OID 16689)
-- Name: actor actor_actor_name_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.actor
    ADD CONSTRAINT actor_actor_name_key UNIQUE (actor_name);


--
-- TOC entry 4917 (class 2606 OID 16687)
-- Name: actor actor_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.actor
    ADD CONSTRAINT actor_pkey PRIMARY KEY (actorid);


--
-- TOC entry 4939 (class 2606 OID 16783)
-- Name: analysis analysis_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.analysis
    ADD CONSTRAINT analysis_pkey PRIMARY KEY (movieid);


--
-- TOC entry 4919 (class 2606 OID 16700)
-- Name: director director_director_name_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.director
    ADD CONSTRAINT director_director_name_key UNIQUE (director_name);


--
-- TOC entry 4921 (class 2606 OID 16698)
-- Name: director director_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.director
    ADD CONSTRAINT director_pkey PRIMARY KEY (directorid);


--
-- TOC entry 4935 (class 2606 OID 16769)
-- Name: financial financial_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial
    ADD CONSTRAINT financial_pkey PRIMARY KEY (movieid);


--
-- TOC entry 4927 (class 2606 OID 16722)
-- Name: genres genres_genre_name_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.genres
    ADD CONSTRAINT genres_genre_name_key UNIQUE (genre_name);


--
-- TOC entry 4929 (class 2606 OID 16720)
-- Name: genres genres_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.genres
    ADD CONSTRAINT genres_pkey PRIMARY KEY (genreid);


--
-- TOC entry 4931 (class 2606 OID 16733)
-- Name: movie movie_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie
    ADD CONSTRAINT movie_pkey PRIMARY KEY (movieid);


--
-- TOC entry 4933 (class 2606 OID 17041)
-- Name: movie movie_title_year_unique; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie
    ADD CONSTRAINT movie_title_year_unique UNIQUE (title, release_year);


--
-- TOC entry 4947 (class 2606 OID 16811)
-- Name: moviesgenres moviesgenres_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.moviesgenres
    ADD CONSTRAINT moviesgenres_pkey PRIMARY KEY (movieid, genreid);


--
-- TOC entry 4943 (class 2606 OID 16802)
-- Name: revsplit revsplit_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.revsplit
    ADD CONSTRAINT revsplit_pkey PRIMARY KEY (splitid);


--
-- TOC entry 4945 (class 2606 OID 16804)
-- Name: revsplit revsplit_region_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.revsplit
    ADD CONSTRAINT revsplit_region_key UNIQUE (region);


--
-- TOC entry 4923 (class 2606 OID 16709)
-- Name: studio studio_pkey; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.studio
    ADD CONSTRAINT studio_pkey PRIMARY KEY (studioid);


--
-- TOC entry 4925 (class 2606 OID 16711)
-- Name: studio studio_studio_name_key; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.studio
    ADD CONSTRAINT studio_studio_name_key UNIQUE (studio_name);


--
-- TOC entry 4941 (class 2606 OID 16826)
-- Name: analysis unique_analysis_movie; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.analysis
    ADD CONSTRAINT unique_analysis_movie UNIQUE (movieid);


--
-- TOC entry 4937 (class 2606 OID 16824)
-- Name: financial unique_financial_movie; Type: CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial
    ADD CONSTRAINT unique_financial_movie UNIQUE (movieid);


--
-- TOC entry 4952 (class 2606 OID 16784)
-- Name: analysis analysis_movieid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.analysis
    ADD CONSTRAINT analysis_movieid_fkey FOREIGN KEY (movieid) REFERENCES public.movie(movieid) ON DELETE CASCADE;


--
-- TOC entry 4951 (class 2606 OID 16770)
-- Name: financial financial_movieid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.financial
    ADD CONSTRAINT financial_movieid_fkey FOREIGN KEY (movieid) REFERENCES public.movie(movieid) ON DELETE CASCADE;


--
-- TOC entry 4948 (class 2606 OID 16744)
-- Name: movie movie_actorid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie
    ADD CONSTRAINT movie_actorid_fkey FOREIGN KEY (actorid) REFERENCES public.actor(actorid);


--
-- TOC entry 4949 (class 2606 OID 16739)
-- Name: movie movie_directorid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie
    ADD CONSTRAINT movie_directorid_fkey FOREIGN KEY (directorid) REFERENCES public.director(directorid);


--
-- TOC entry 4950 (class 2606 OID 16734)
-- Name: movie movie_studioid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.movie
    ADD CONSTRAINT movie_studioid_fkey FOREIGN KEY (studioid) REFERENCES public.studio(studioid);


--
-- TOC entry 4953 (class 2606 OID 16817)
-- Name: moviesgenres moviesgenres_genreid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.moviesgenres
    ADD CONSTRAINT moviesgenres_genreid_fkey FOREIGN KEY (genreid) REFERENCES public.genres(genreid) ON DELETE CASCADE;


--
-- TOC entry 4954 (class 2606 OID 16812)
-- Name: moviesgenres moviesgenres_movieid_fkey; Type: FK CONSTRAINT; Schema: public; Owner: postgres
--

ALTER TABLE ONLY public.moviesgenres
    ADD CONSTRAINT moviesgenres_movieid_fkey FOREIGN KEY (movieid) REFERENCES public.movie(movieid) ON DELETE CASCADE;


-- Completed on 2026-04-17 17:56:25

--
-- PostgreSQL database dump complete
--