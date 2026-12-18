"""Stable English names used in API responses.

PyJHora's own display lists include symbols and can change with its language
setting, so the API keeps its own fixed names. Indexes follow PyJHora's
conventions: planets 0 = Sun ... 8 = Ketu, signs 0 = Aries ... 11 = Pisces.
"""

PLANETS = [
    "Sun",
    "Moon",
    "Mars",
    "Mercury",
    "Jupiter",
    "Venus",
    "Saturn",
    "Rahu",
    "Ketu",
]

SIGNS = [
    "Aries",
    "Taurus",
    "Gemini",
    "Cancer",
    "Leo",
    "Virgo",
    "Libra",
    "Scorpio",
    "Sagittarius",
    "Capricorn",
    "Aquarius",
    "Pisces",
]

NAKSHATRAS = [
    "Ashwini",
    "Bharani",
    "Krittika",
    "Rohini",
    "Mrigashira",
    "Ardra",
    "Punarvasu",
    "Pushya",
    "Ashlesha",
    "Magha",
    "Purva Phalguni",
    "Uttara Phalguni",
    "Hasta",
    "Chitra",
    "Swati",
    "Vishakha",
    "Anuradha",
    "Jyeshtha",
    "Mula",
    "Purva Ashadha",
    "Uttara Ashadha",
    "Shravana",
    "Dhanishta",
    "Shatabhisha",
    "Purva Bhadrapada",
    "Uttara Bhadrapada",
    "Revati",
]

TITHIS = [
    "Pratipada",
    "Dwitiya",
    "Tritiya",
    "Chaturthi",
    "Panchami",
    "Shashthi",
    "Saptami",
    "Ashtami",
    "Navami",
    "Dashami",
    "Ekadashi",
    "Dwadashi",
    "Trayodashi",
    "Chaturdashi",
]


def enum_value(name: str) -> str:
    """API enum spelling of a display name: `Purva Phalguni` -> `PURVA_PHALGUNI`."""
    return name.upper().replace(" ", "_").replace("-", "_")


PLANET_ENUMS = [enum_value(n) for n in PLANETS]
SIGN_ENUMS = [enum_value(n) for n in SIGNS]
NAKSHATRA_ENUMS = [enum_value(n) for n in NAKSHATRAS]
