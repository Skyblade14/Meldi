import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.felder import An, Inhalt, einzeilig


@pytest.mark.parametrize(
    "zeichen",
    ["\x00", "\x08", "\n", "\x0b", "\x1f", "\x7f", "\x80", "\x85", "\x9f", "\u2028", "\u2029"],
    ids=repr,
)
def test_einzeilig_ersetzt_steuerzeichen_durch_ein_leerzeichen(zeichen):
    assert einzeilig(f"a{zeichen}b") == "a b"


def test_einzeilig_macht_aus_einer_folge_ein_leerzeichen():
    assert einzeilig("a\r\n\x00\u2028b") == "a b"


def test_einzeilig_laesst_tab_umlaute_und_emoji_stehen():
    text = "EA\tBrand Übung ß 🚒 \xa0x"
    assert einzeilig(text) == text


def test_an_entfernt_raender_auch_nach_dem_ersetzen():
    assert TypeAdapter(An).validate_python("\x00 ELW \u2028") == "ELW"


def test_inhalt_bleibt_mehrzeilig():
    assert TypeAdapter(Inhalt).validate_python("\n a\nb \n") == "a\nb"


@pytest.mark.parametrize("typ", [An, Inhalt])
def test_wert_der_kein_text_ist_wird_abgelehnt(typ):
    with pytest.raises(ValidationError):
        TypeAdapter(typ).validate_python(5)
