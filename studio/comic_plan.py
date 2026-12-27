"""Komik Bersuara studio plan: onboarding flow, defaults, review loop.

Single source of truth for the plan agreed 2026-12-23 (Fahmi + Claude
review). The skill doc mirrors this module; tests pin the numbers.
"""

CREATOR_TRACKS = ("ugc", "komik_bersuara", "remake_viral", "clipper_sosmed")
CREATOR_TRACK_LABELS = {
    "ugc": "UGC",
    "komik_bersuara": "Komik Bersuara",
    "remake_viral": "Remake Viral",
    "clipper_sosmed": "Clipper & Distro Sosmed",
}
CREATOR_TRACK_WAKES = {
    "ugc": "/ugc",
    "komik_bersuara": "/komik",
    "remake_viral": "/remake",
    "clipper_sosmed": "/clip + /sosmed",
}
# Mode-aware chat onboarding: 3 langkah. Character visual / S00 only for
# UGC and Komik. Remake Viral and Clipper skip that leftover linear script.
ONBOARDING_MAX_STEP = 3
TRACKS_NEED_CHARACTER_VISUAL = ("ugc", "komik_bersuara")
TRACKS_SKIP_CHARACTER_VISUAL = ("remake_viral", "clipper_sosmed")
# Legacy values from the earlier manhwa onboarding, normalized on read.
LEGACY_TRACK_ALIASES = {
    "manhwa_manga_animation": "komik_bersuara",
    "both": "komik_bersuara",
    "remake": "remake_viral",
    "/remake": "remake_viral",
    "clip": "clipper_sosmed",
    "clipper": "clipper_sosmed",
    "sosmed": "clipper_sosmed",
    "/clip": "clipper_sosmed",
    "/sosmed": "clipper_sosmed",
}

STYLE_CATALOG = (
    {"id": "pastoral_lukis_hangat", "label": "Pastoral lukis hangat", "default": True},
    {"id": "aksi_sinematik_cahaya", "label": "Aksi sinematik penuh efek cahaya"},
    {"id": "slice_of_life_lembut", "label": "Slice-of-life lembut detail latar"},
    {"id": "duel_dialog_simbolik", "label": "Duel dialog grafis simbolik"},
    {"id": "manhwa_webtoon_gelap", "label": "Manhwa webtoon gelap garis tajam"},
    {"id": "anime_full_colorful", "label": "Anime full colorful"},
    {"id": "watercolor_lembut", "label": "Watercolor lembut"},
    {"id": "chibi_lucu", "label": "Chibi lucu"},
)
# Studio references shown to the user when choosing a style. Names are
# for choosing only; generation prompts use the description label so
# generators/monetization do not trip on studio names or copied designs.
STUDIO_REFERENCES = {
    "pastoral_lukis_hangat": ("Studio Ghibli", "Studio Ponoc"),
    "aksi_sinematik_cahaya": ("ufotable", "MAPPA", "A-1 Pictures"),
    "slice_of_life_lembut": ("Kyoto Animation", "P.A. Works", "Doga Kobo"),
    "duel_dialog_simbolik": ("Shaft", "David Production"),
    "manhwa_webtoon_gelap": ("A-1 Pictures (Solo Leveling)", "MAPPA"),
    "anime_full_colorful": ("Trigger", "Wit Studio", "CloverWorks"),
    "watercolor_lembut": ("Studio Ghibli", "Science SARU", "CoMix Wave (Makoto Shinkai)"),
    "chibi_lucu": ("Doga Kobo", "Toei Animation"),
}
STYLE_BUTTONS = ("pakai_ini", "coba_yang_lain", "campur_dua_gaya")
TITLE_BUTTONS = ("pakai_judul_ini", "coba_yang_lain", "judul_sendiri")
TITLE_CANDIDATES = 10
TITLE_COVER_FINALISTS = 3
CHARACTER_COUNT_OPTIONS = (3, 5, 8)  # plus custom; default 5
DEFAULT_CHARACTER_COUNT = 5

EPISODE_DEFAULTS = {
    "format": "9:16",  # default; 16:9 has its own panel/subtitle layout
    "asset_mode": "frame_sequence_tts",
    "audio_mode": "tts",
    "story_seconds": 90,  # opening/recap/preview are OUTSIDE this
    "opening_recap_preview_max_seconds": 15,
    "pages": 24,
    "dialogue_words": (140, 160),
    "season_episodes": 12,
    "music": "tema latar film, lembut, tidak menutupi dialog",
    # SFX/ambience layer is REQUIRED, cued per page/beat in storyboard:
    # ambience follows location (angin, hujan, sungai, kota, dungeon);
    # action SFX follow visible source (palu dipukul, ledakan, pedang
    # berdenting, pintu, langkah, monster). Full Muse: synthesized/
    # library, 0 ElevenLabs credit. ElevenLabs mode: text-to-sound
    # effects only after quote approval; reuse library SFX first.
    "sfx_ambience": "wajib per beat: ambience lokasi + SFX sumber bunyi terlihat",
    "background": "hidup, menyesuaikan lokasi tokoh",
    "space": "normal, tidak terlalu rame",
    "subtitle": "putih outline hitam lower-middle, tanpa bar hitam",
    "delivery": "file langsung, tanpa ZIP",
}

# SFX/ambience source choice, shown with engine choice before pilot.
# User picks one number, or 4 (mix) naming the numbers to combine,
# e.g. "mix 1+3" or "mix 3+2". Default recommendation: mix 1+3
# (local library + free internet banks, 0 credit); ElevenLabs (2)
# only for exact sounds not found elsewhere, after quote approval.
SFX_SOURCES = {
    1: ("sfx_lokal", "library lokal + sintesis Muse, 0 kredit"),
    2: ("sfx_elevenlabs", "text-to-sound ElevenLabs, quote+persetujuan dulu"),
    3: ("sfx_free_internet", "Pixabay/Mixkit/Sonniss/Freesound CC0-CC BY/YT Audio Library, cek lisensi per file"),
    4: ("sfx_mix", "campuran, user menyebut nomor kombinasinya mis. mix 1+3"),
}

FLOW_STEPS = (
    "fondasi",        # genre, target penonton, bahasa, format
    "pilih_judul",
    "pilih_grafis_studio",  # katalog 17 studio x 10 contoh, tampil setelah judul dikunci
    "pilih_dunia",    # WAJIB: user memilih dunia (kota/dungeon/guild/aturan
                      # visual lokasi) dari opsi bernomor + Coba yang lain;
                      # jangan loncat ke karakter/episode sebelum dikunci
    "story_bible",    # premis, aturan dunia, konflik, ending, outline
    "pilih_karakter", # jumlah + nama cast
    "buat_karakter_satu_per_satu",  # WAJIB satu tokoh per giliran: desain,
                      # ekspresi, kostum, suara -> user kunci/revisi ->
                      # baru tokoh berikutnya; DILARANG cast sekaligus jadi
    "storyboard_12_halaman",  # WAJIB tampilkan 12 halaman utama episode
                      # satu-satu (1 foto per halaman) untuk dinilai user
                      # SEBELUM expand 24 halaman/suara/render episode;
                      # dilarang langsung jadi video tanpa fase ini
    "season_mesin_estimasi",  # estimasi kredit satu season di depan
    "pilih_sumber_sfx",       # SFX_SOURCES 1-4, mix sebut nomor kombinasinya
    "tes_pilot_3_halaman",
    "produksi_episode",
    "rilis",          # opening/ending, recap, preview, thumbnail, caption, MP4+SRT
    "manual_atau_otonom",
    "season2_ova_movie",
)

REVIEW_COMMANDS = {
    "/ugc reviewtest": {
        "isi": "simulasi 5 tipe penonton: mute, fans genre, komedi/relate, anime/manga, awam gampang skip",
        "skor": ("hook", "kejelasan", "ketegangan", "reveal", "lega", "share"),
        "lolos": "rata-rata >= 7/10 dan hook >= 7",
    },
    "/egm brainstorm": {
        "isi": "minimal 5 arah perbaikan/ide episode berikutnya",
        "lolos": "dipilih 1 arah utama + 1 cadangan",
    },
    "/egm review full critic": {
        "isi": "kritik penuh blocker/major/nit: cerita, visual, suara, subtitle, konsistensi",
        "lolos": "0 blocker dan major <= 2 dengan rencana perbaikan tertulis",
    },
}

AUTONOMOUS_BRAKES = {
    "credit_cap_per_episode": "sesuai quote yang disetujui",
    "max_revision_rounds": 2,
    "stop_and_ask": "gagal atau biaya melewati quote",
    "review_loop_before_next_episode": tuple(REVIEW_COMMANDS),
    "auto_approve": "hanya G5, atau G3 dengan referensi lama",
    "always_user": ("table-read suara", "publikasi"),
}

MOVIE_SCALE_PER_MINUTE = {"pages": 16, "dialogue_words": (95, 100)}


def movie_scale(minutes):
    """Pages and dialogue words for a movie of `minutes` (3-act, per-part)."""
    if minutes <= 0:
        raise ValueError("movie minutes must be positive")
    lo, hi = MOVIE_SCALE_PER_MINUTE["dialogue_words"]
    return {
        "minutes": minutes,
        "pages": round(MOVIE_SCALE_PER_MINUTE["pages"] * minutes),
        "dialogue_words": (round(lo * minutes), round(hi * minutes)),
        "structure": "3 babak, produksi per bagian",
    }


def season_estimate(episodes=EPISODE_DEFAULTS["season_episodes"],
                    pages_per_episode=EPISODE_DEFAULTS["pages"]):
    return {"episodes": episodes, "pages": episodes * pages_per_episode}


def normalize_track(value):
    track = LEGACY_TRACK_ALIASES.get(str(value or "").strip(), str(value or "").strip())
    if track not in CREATOR_TRACKS:
        raise ValueError(f"Invalid creator_track {value!r}; expected one of {CREATOR_TRACKS}")
    return track


def track_needs_character_visual(value):
    """True when Langkah 2 asks for Anime/photoreal/self-photo + S00."""
    key = LEGACY_TRACK_ALIASES.get(str(value or "").strip(), str(value or "").strip())
    return key in TRACKS_NEED_CHARACTER_VISUAL
