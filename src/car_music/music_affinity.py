"""
Genre taxonomy for playlist recommendation scoring.

Three-layer genre hierarchy:

    Level 1 — Culture/language group  (spanish_latin, english_pop, english_rock, english_rb, italian_european)
    Level 2 — Genre tag               (the strings actually written into ID3 tags)
    Level 3 — Variations              (sub-genres and aliases from MusicBrainz/yt-dlp)

Artist groups:
    Named clusters of culturally similar artists. Used to score candidate tracks
    whose artist appears in the same group as playlist artists.

Scoring weights (applied per matching playlist track, normalised by playlist size):

    Genre: exact Level 2 match        → 1.00
    Genre: same Level 2 parent (L3)   → 0.85
    Genre: same Level 1 group         → 0.50
    Genre: related Level 1 groups     → CROSS_CULTURE_SIMILARITY value
    Artist group: same group          → 0.40
    Language: same language           → 0.15
"""

from __future__ import annotations

# ── Genre hierarchy ───────────────────────────────────────────────────────────
# Structure: { level1_group: { "Level 2 Tag": ["variation", ...] } }
# Level 2 keys are the strings actually written into MP3 ID3 tags.
# Level 3 values are sub-genre strings that may arrive from MusicBrainz or yt-dlp.

GENRE_HIERARCHY: dict[str, dict[str, list[str]]] = {

    # ── Spanish / Latin ───────────────────────────────────────────────────────
    "spanish_latin": {
        "Salsa": [
            "Salsa Romántica", "Salsa Romantica", "Salsa Dura", "Salsa Cubana",
            "Salsa Clásica", "Salsa Clasica", "Salsa Brava", "New York Salsa",
            "Salsa New York", "Timba", "Son Cubano", "Son Montuno", "Guaracha",
            "Cha-Cha-Cha", "Cha Cha Cha", "Mambo", "Rumba", "Guaguancó",
            "Guaguanco", "Danzón", "Danzon", "Afro-Cuban", "Afro Cuban",
            "Latin Jazz", "Bolero", "Canción Cubana",
        ],
        "Cubaton": [
            "Cuban Reggaeton", "Reparto", "Reparto Cubano", "Dembow Cubano",
            "Música Urbana Cubana",
        ],
        "Reggaeton": [
            "Latin Trap", "Trap Latino", "Dembow", "Perreo", "Reggaetón",
            "Puerto Rican Reggaeton", "Urban Latin",
        ],
        "Romantic Spanish": [
            "Balada", "Balada Romántica", "Balada Romantica", "Romantica",
            "Romántica", "Bolero", "Latin Ballad", "Balada Española",
            "Canción Romántica",
        ],
        "Spanish music": [
            "Flamenco", "Flamenco Pop", "Nuevo Flamenco", "Neo Flamenco",
            "Rumba Flamenca", "Pop Latino", "Pop en Español", "Pop Español",
        ],
        "Spanish Urban": [
            "Urban Latin", "Latin Urban", "Rock en Español", "Rock en Espanol",
            "Latin Alternative", "Latin Indie", "Latin Rock", "Latin Electro",
            "Trap Español", "Trap Espanol",
        ],
        "Bachata": [
            "Bachata Romántica", "Bachata Romantica", "Bachata Moderna",
        ],
        "Merengue": [
            "Merengue Típico", "Merengue Tipico", "Merengue Urbano",
        ],
        "Cumbia": [
            "Cumbia Villera", "Cumbia Colombiana", "Cumbia Pop",
        ],
        "Vallenato": [
            "Vallenato Pop",
        ],
        "Ranchera": [
            "Mariachi", "Norteño", "Norteno", "Grupero", "Regional Mexican",
        ],
    },

    # ── English Pop ───────────────────────────────────────────────────────────
    "english_pop": {
        "POP English": [
            "Pop", "Dance Pop", "Electropop", "Synth Pop", "Synthpop",
            "New Wave", "Teen Pop", "Indie Pop", "Art Pop", "Dream Pop",
            "Chamber Pop", "Bubblegum Pop", "Europop", "Disco", "Nu-Disco",
            "Funk Pop", "Hyperpop", "Bedroom Pop", "City Pop",
        ],
        "Soft Rock": [
            "Adult Contemporary", "Acoustic", "Singer-Songwriter",
            "Easy Listening", "Quiet Storm",
        ],
    },

    # ── English Rock ──────────────────────────────────────────────────────────
    "english_rock": {
        "Pop Rock English": [
            "Pop Rock", "Alternative", "Alternative Rock", "Indie Rock",
            "Indie", "Britpop", "Post-Punk", "Punk Pop", "Emo",
            "Modern Rock", "Garage Rock",
        ],
        "Classic English": [
            "Classic Rock", "Album Rock", "Arena Rock", "Folk Rock",
            "Heartland Rock", "Hard Rock", "Glam Rock", "Country Rock",
        ],
        "Grunge": [
            "Post-Grunge",
        ],
        "Punk": [
            "Punk Rock", "Hardcore Punk",
        ],
    },

    # ── English R&B / Soul ────────────────────────────────────────────────────
    "english_rb": {
        "R&B": [
            "Neo-Soul", "Neo Soul", "Contemporary R&B", "Soul", "Motown",
            "Funk", "Urban Contemporary", "Rhythm and Blues",
            "Blue-Eyed Soul", "Blue Eyed Soul", "New Jack Swing",
            "Gospel", "Alternative R&B", "Trap Soul", "Pop R&B",
        ],
    },

    # ── Italian / Romance European ────────────────────────────────────────────
    "italian_european": {
        "Italian music": [
            "Italian Pop", "Musica Italiana", "Canzone Italiana",
            "Italian Rock", "Italian Ballad", "Canzone",
        ],
        "French Pop": [
            "Chanson", "Chanson Française", "Chanson Francaise",
            "French Chanson",
        ],
        "European Pop": [
            "Schlager", "Portuguese Pop", "Fado",
        ],
    },
}


# ── Artist groups ─────────────────────────────────────────────────────────────
# Named clusters of culturally and stylistically similar artists.
# Artist matching is case-insensitive at lookup time.

ARTIST_GROUPS: dict[str, list[str]] = {

    "cuban_salsa": [
        "Habana de Primera", "Los Van Van", "Manolito y su Trabuco", "Bamboleo",
        "NG La Banda", "Charanga Habanera", "Issac Delgado", "Paulito FG",
        "Adalberto Álvarez y su Son", "Adalberto Alvarez y su Son",
        "El Tosco", "Buena Vista Social Club", "Compay Segundo",
        "Ibrahim Ferrer", "Omara Portuondo", "Celia Cruz", "Juan Formell",
        "Eliades Ochoa", "Havana D'Primera", "Alexander Abreu",
        "Pupy y los que Son Son", "El Medico de la Salsa",
    ],

    "cuban_reggaeton": [
        "El Chacal", "Jacob Forever", "Gente de Zona", "El Micha",
        "Yomil y El Dany", "Chocolate MC", "Lenier Mesa", "Osmani García",
        "Osmani Garcia", "Baby Lores", "El Taiger", "Yulién Oviedo",
        "Yulien Oviedo", "Mark B", "Waldo y su Balsero", "Eddy K",
        "Divan", "La Reina", "Srta Dayana", "Oniel Bebeshito",
        "Harold CM", "El Uniko", "Maikel Delacalle", "Descemer Bueno",
        "Cimafunk", "El Chulo", "DJ Unic", "Alexander Delgado",
        "Randy Malcom", "Bebeshito", "Ronkalunga"
    ],

    "reggaeton_latin": [
        "Bad Bunny", "J Balvin", "Ozuna", "Anuel AA", "Karol G",
        "Rauw Alejandro", "Myke Towers", "Daddy Yankee", "Don Omar",
        "Wisin & Yandel", "Wisin", "Yandel", "Nicky Jam", "Sech",
        "Jhay Cortez", "Lunay", "Eladio Carrión", "Eladio Carrion",
        "Farruko", "Tego Calderón", "Tego Calderon", "Arcángel", "Arcangel",
        "Bryant Myers", "Mora", "De La Ghetto", "Justin Quiles",
        "El Alfa", "Jhayco", "Maluma", "CNCO", "Piso 21", "La Rosalia"
    ],

    "spanish_pop_romantic": [
        "Alejandro Sanz", "Enrique Iglesias", "Luis Miguel", "Marc Anthony",
        "Romeo Santos", "Shakira", "Pablo Alborán", "Pablo Alboran",
        "José José", "Jose Jose", "Juan Gabriel", "Ricardo Arjona",
        "Juanes", "Chayanne", "Ricky Martin", "Paulina Rubio",
        "Gloria Estefan", "Carlos Vives", "Maná", "Mana", "Ana Gabriel",
        "Vicente Fernández", "Vicente Fernandez", "Pepe Aguilar",
        "Reik", "Camila", "Sin Bandera", "Laura Pausini",
        "Cristian Castro", "Luis Fonsi", "Sebastian Yatra",
        "Sebastián Yatra", "Nicky Jam", "Becky G",
    ],

    "spanish_urban": [
        "C Tangana", "Rosalía", "Rosalia", "Bad Gyal", "Quevedo",
        "Bizarrap", "Cruz Cafuné", "Cruz Cafune", "Dellafuente",
        "Morad", "Natos y Waor", "Aitana", "Vetusta Morla",
        "Zahara", "El Kanka", "Taburete", "Fito y Fitipaldis",
        "Los Planetas", "Nach", "Jarabe de Palo", "Estopa",
        "Maikel Delacalle", "Jhay Cortez", "Ozuna",
    ],

    "english_pop_modern": [
        "The Weeknd", "Lady Gaga", "Justin Bieber", "Ariana Grande",
        "Dua Lipa", "Harry Styles", "Olivia Rodrigo", "Billie Eilish",
        "Ed Sheeran", "Taylor Swift", "Sam Smith", "Shawn Mendes",
        "Lizzo", "Sia", "Katy Perry", "Rihanna", "Bruno Mars",
        "Post Malone", "Selena Gomez", "Maroon 5", "OneRepublic",
        "Imagine Dragons", "Lorde", "Halsey", "Camila Cabello",
        "Charlie Puth", "Bebe Rexha", "Ava Max", "Doja Cat",
        "SZA", "Khalid", "Troye Sivan", "Tate McRae", "Sabrina Carpenter",
        "Gracie Abrams", "Coldplay"
    ],

    "english_pop_classic": [
        "Mariah Carey", "Whitney Houston", "Celine Dion", "Backstreet Boys",
        "Britney Spears", "Michael Jackson", "Madonna", "George Michael",
        "Wham!", "Spice Girls", "Destiny's Child", "Jennifer Lopez",
        "Christina Aguilera", "Janet Jackson", "TLC", "Boys II Men",
        "Ace of Base", "Roxette", "ABBA", "No Doubt", "Gwen Stefani",
        "Pet Shop Boys", "Take That", "Savage Garden", "Aqua",
        "Boyz II Men", "En Vogue", "SWV", "All Saints",
        "Destiny's Child",
    ],

    "english_rock_classic": [
        "Queen", "Fleetwood Mac", "Eagles", "Coldplay", "U2", "The Police",
        "Sting", "Phil Collins", "Elton John", "Bruce Springsteen",
        "Tom Petty", "Tom Petty and the Heartbreakers", "Dire Straits",
        "Eric Clapton", "Santana", "Journey", "David Bowie", "Rod Stewart",
        "Billy Joel", "Genesis", "Peter Gabriel", "Supertramp", "Toto",
        "Simple Minds", "Eurythmics", "Annie Lennox", "Hall & Oates",
        "Lionel Richie", "Kenny Rogers", "John Denver", "James Taylor",
        "Simon & Garfunkel", "Paul Simon", "Cat Stevens",
        "Van Morrison", "The Rolling Stones", "The Beatles",
        "Led Zeppelin", "Pink Floyd", "The Who",
    ],

    "english_rock_alternative": [
        "Radiohead", "Oasis", "Blur", "R.E.M.", "Foo Fighters", "Green Day",
        "Muse", "Arctic Monkeys", "The Killers", "Weezer",
        "Smashing Pumpkins", "Pearl Jam", "Nirvana", "Soundgarden",
        "Red Hot Chili Peppers", "The Strokes", "Franz Ferdinand",
        "Interpol", "Beck", "The National", "Death Cab for Cutie",
        "Modest Mouse", "Arcade Fire", "Vampire Weekend",
        "Alt-J", "The 1975", "Hozier", "Twenty One Pilots",
    ],

    "english_rb_soul": [
        "Stevie Wonder", "Marvin Gaye", "Al Green", "John Legend",
        "Amy Winehouse", "Anderson .Paak", "Aretha Franklin", "Ray Charles",
        "James Brown", "Sam Cooke", "Bill Withers", "Earth Wind & Fire",
        "Earth, Wind & Fire", "Diana Ross", "Alicia Keys", "Mary J. Blige",
        "Usher", "Beyoncé", "Beyonce", "Erykah Badu", "Maxwell",
        "Sade", "D'Angelo", "Luther Vandross", "Smokey Robinson",
        "Curtis Mayfield", "Otis Redding", "Gladys Knight",
        "Lionel Richie", "Chaka Khan", "Whitney Houston",
        "Bruno Mars", "Anderson Paak",
    ],

    "italian_pop": [
        "Eros Ramazzotti", "Andrea Bocelli", "Laura Pausini", "Zucchero",
        "Tiziano Ferro", "Vasco Rossi", "Lucio Battisti", "Lucio Dalla",
        "Jovanotti", "Ligabue", "Elisa", "Giorgia", "Claudio Baglioni",
        "Mina", "Ornella Vanoni", "Fabrizio De André", "Fabrizio De Andre",
        "Riccardo Cocciante", "Umberto Tozzi", "Pino Daniele",
        "Antonello Venditti", "Francesco De Gregori", "Francesco Guccini",
        "Gianna Nannini", "Irene Grandi", "Emma Marrone",
        "Marco Mengoni", "Mahmood",
    ],
}


# ── Language map ──────────────────────────────────────────────────────────────
# Maps Level 1 group → language string.

LANGUAGE_MAP: dict[str, str] = {
    "spanish_latin":    "spanish",
    "english_pop":      "english",
    "english_rock":     "english",
    "english_rb":       "english",
    "italian_european": "italian",
}


# ── Cross-culture similarity ──────────────────────────────────────────────────
# Affinity between *different* Level 1 groups (0.0–1.0).
# Pairs not listed → 0.0.

_RAW_CROSS: dict[tuple[str, str], float] = {
    # Romance language family
    ("spanish_latin",    "italian_european"): 0.30,
    # English genres are close to each other
    ("english_pop",      "english_rock"):     0.65,
    ("english_pop",      "english_rb"):       0.50,
    ("english_rock",     "english_rb"):       0.30,
    # Cross-language (lower)
    ("spanish_latin",    "english_rb"):       0.25,  # shared Afro-Caribbean roots
    ("spanish_latin",    "english_pop"):      0.20,
    ("spanish_latin",    "english_rock"):     0.15,
    ("english_pop",      "italian_european"): 0.20,
    ("english_rock",     "italian_european"): 0.15,
    ("english_rb",       "italian_european"): 0.10,
}

CROSS_CULTURE_SIMILARITY: dict[tuple[str, str], float] = {}
for (_a, _b), _v in _RAW_CROSS.items():
    CROSS_CULTURE_SIMILARITY[(_a, _b)] = _v
    CROSS_CULTURE_SIMILARITY[(_b, _a)] = _v


# ── Precomputed lookups ───────────────────────────────────────────────────────
# Built once at import time for O(1) resolution.

# lowercase level2 → (level1, original_level2)
_L2_LOOKUP: dict[str, tuple[str, str]] = {}
# lowercase level3 → (level1, original_level2)
_L3_LOOKUP: dict[str, tuple[str, str]] = {}

for _l1, _genres in GENRE_HIERARCHY.items():
    for _l2, _variations in _genres.items():
        _L2_LOOKUP[_l2.lower()] = (_l1, _l2)
        for _var in _variations:
            _L3_LOOKUP[_var.lower()] = (_l1, _l2)

# lowercase artist name → group
_ARTIST_LOOKUP: dict[str, str] = {
    _a.lower(): _group
    for _group, _artists in ARTIST_GROUPS.items()
    for _a in _artists
}


# ── Public helpers ────────────────────────────────────────────────────────────

def resolve_genre(genre_str: str) -> tuple[str | None, str | None]:
    """
    Resolve any genre string to (level1_group, level2_genre).

    Handles both Level 2 tags and Level 3 variations (case-insensitive).
    Returns (None, None) if the string is not in the taxonomy.
    """
    key = genre_str.lower().strip()
    result = _L2_LOOKUP.get(key) or _L3_LOOKUP.get(key)
    if result:
        return result
    return None, None


def artist_group_of(artist_name: str) -> str | None:
    """Return the artist group for a name, or None if unmapped."""
    return _ARTIST_LOOKUP.get(artist_name.lower().strip())


def language_of_genre(genre_str: str) -> str | None:
    """Return the language for a genre string, derived from its Level 1 group."""
    l1, _ = resolve_genre(genre_str)
    return LANGUAGE_MAP.get(l1) if l1 else None


def cross_culture_sim(group_a: str, group_b: str) -> float:
    """Cross-culture affinity between two Level 1 groups (0.0–1.0)."""
    if group_a == group_b:
        return 0.0
    return CROSS_CULTURE_SIMILARITY.get((group_a, group_b), 0.0)
