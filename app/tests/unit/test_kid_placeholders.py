"""Each Kid as Kid A, Kid B and back (kid_placeholders), straight from the text in and out."""
from __future__ import annotations

import pytest

from family_brief.config import Kid
from family_brief.kid_placeholders import KidPlaceholders, first_name_alone, namesakes_of, shares_surname, surnames_beside

KIDS = KidPlaceholders([Kid(name="Mia Virtanen", everyday_name="Mimi", aliases=["小米", " "]),
                        Kid(name="Pekka"), Kid(name="Elias"), Kid(name="Bo")])


@pytest.mark.parametrize("text, masked", [
    ("Mia Virtanen tulee", "Kid A tulee"),          # the full name, not its first name and a stray surname
    ("Mia ja Mimi", "Kid A ja Kid A"),              # the first name of a full name and the everyday name
    ("MIA", "Kid A"),
    ("小米明天去远足", "Kid A明天去远足"),             # a Chinese alias needs no word boundary
    ("Mialle", "Kid A:lle"),                        # a Finnish case ending goes after a colon
    ("Mimikin", "Kid A:kin"),
    ("Pekan kaveri", "Kid B:n kaveri"),             # Pekka's stem changes before the ending
    ("Pekkakaan ei", "Kid B:kaan ei"),
    ("Eliaksen reppu", "Kid C:n reppu"),
    ("Bolle", "Kid D:lle"),                         # a name too short for stems still takes an ending
    ("Miami", "Miami"),                             # inside a longer word
    ("Kid A", "Kid A"),
])
def test_mask_puts_each_kids_names_as_their_placeholder(text, masked):
    assert KIDS.mask(text) == masked


@pytest.mark.parametrize("text, restored", [
    ("Kid A", "Mimi"),                              # the name the Brief calls them by
    ("Kid A:lle", "Mimille"),                       # an ending joins a name ending in a vowel
    ("Kid B:lle", "Pekalle"),                       # with the stem Pekka takes
    ("Kid A:kin", "Mimikin"),
    ("Kid A:lta", "Mimiltä"),                       # in the name's vowel harmony (#1118)
    ("Kid B:ssä", "Pekassa"),
    ("Kid B:kään", "Pekkakaan"),
    ("Kid C:n", "Elias:n"),                         # and keeps its colon after a consonant
    ("Kid E", "Kid E"),                             # no fifth Kid
    ("Kid Ab", "Kid Ab"),                           # not a placeholder
])
def test_restore_puts_back_the_name_the_brief_uses(text, restored):
    assert KIDS.restore(text) == restored


def test_a_term_two_kids_share_stands_for_the_first():
    kids = KidPlaceholders([Kid(name="Mia"), Kid(name="mia", aliases=["Leo"])])

    assert kids.mask("mia ja Leo") == "Kid A ja Kid B"


def test_no_kids_leave_the_text_as_it_is():
    assert KidPlaceholders([]).mask("Mia") == "Mia"


def test_only_26_kids_get_a_letter():
    assert len(KidPlaceholders([Kid(name=f"Kid{i}") for i in range(30)]).kids) == 26
    assert KidPlaceholders.placeholder(25) == "Kid Z"


@pytest.mark.parametrize("name", ["Harjanlehto Eevi Maria", "Eevi Maria Harjanlehto"])
@pytest.mark.parametrize("text, masked", [
    ("Eevi Harjanlehdon luistimet", "Kid A:n luistimet"),
    ("Harjanlehdon Eeville", "Kid A:lle"),
    ("Harjanlehto, Eevi", "Kid A"),
    ("Harjanlehto Eevi Maria", "Kid A"),
    ("Eevi Maria Harjanlehto", "Kid A"),
    ("Eevi H:n reppu, eevi h:lle", "Kid A:n reppu, Kid A:lle"),
    ("Eevi H's hat", "Kid A's hat"),
    ("Koot: Eevi H, Iida M", "Koot: Kid A H, Iida M"),      # may be a size
    ("Eevi S:n pipo, Eevi Salmisen", "Kid A S:n pipo, Kid A Salmisen"),   # another's, masked before the Kids
    ("Eevi, Iida ja Eevi", "Kid A, Iida ja Kid A"),
    ("Maria, Eevi ja Otto", "Maria, Kid A ja Otto"),        # a second name is another child's here
    ("Eevi M:n pipo", "Kid A M:n pipo"),
])
def test_the_kids_own_surname_and_initial_go_with_the_first_name(name, text, masked):
    assert KidPlaceholders([Kid(name=name, everyday_name="Eevi")]).mask(text) == masked


@pytest.mark.parametrize("name, text, masked", [
    ("Aino Ranta", "Viekö joku Ainon rannalle klo 12?", "Viekö joku Kid A:n rannalle klo 12?"),
    ("Aino Lahti", "Vien Ainon Lahteen lauantaina", "Vien Kid A:n Lahteen lauantaina"),
    ("Emma Su", "Haen Emman su klo 15", "Haen Kid A:n su klo 15"),
])
def test_a_word_like_the_kids_surname_stays(name, text, masked):
    assert KidPlaceholders([Kid(name=name, everyday_name=name.split()[0])]).mask(text) == masked


def test_without_an_everyday_name_no_word_is_taken_for_the_surname():
    kids = KidPlaceholders([Kid(name="Virtanen Aino"), Kid(name="Virtanen Otto")])

    assert kids.mask("Otto Virtanen on kipeä") != "Kid A on kipeä"


def test_siblings_with_one_surname_stay_two():
    kids = KidPlaceholders([Kid(name="Virtanen Mia", everyday_name="Mia"), Kid(name="Virtanen Otto", everyday_name="Otto")])

    assert kids.mask("Mia Virtanen ja Otto Virtasen reppu, Mia ja Otto V:n") == "Kid A ja Kid B:n reppu, Kid A ja Kid B:n"


def test_mask_all_and_restore_all_walk_lists_and_dicts():
    masked = KIDS.mask_all({"a": ["Mia", 1, None], "b": "Pekka", "name": "Mia"}, keep=["name"])

    assert masked == {"a": ["Kid A", 1, None], "b": "Kid B", "name": "Mia"}
    assert KIDS.restore_all(["Kid A", {"x": "Kid B"}, 3]) == ["Mimi", {"x": "Pekka"}, 3]


EEVI = Kid(name="Harjanlehto Eevi Maria", everyday_name="Eevi", aliases=["Eve", "小薇"])


@pytest.mark.parametrize("text, others", [
    ("Kati (Eevi S:n äiti)", ["Eevi S:n äiti"]),       # a parent's name in the class chat
    ("Eevi S's hat, Eevi S. and Eve K:lle", ["Eevi S:n äiti", "Eve K:n äiti"]),
    ("Eevi S. äiti here", ["Eevi S:n äiti"]),
    ("Koot: Eevi S, Iida M. Eevi L. Eevi S kiitos", []),   # shirt sizes, the Kid's own
    ("Ryhmät: Eevi A, Iida B. Eevi A:ssa", []),            # groups
    ("Eevi H:n pipo ja Eevi M", []),                   # the Kid's own surname and second name
    ("Eevi tulee. Eevi T2017, Eevi A-ryhmään", []),    # a team and a group are no surname
    ("Can Eevi I mean tomorrow", []),
    ("Reevi S, Eevi Sofia, eevi s", []),
    ("小薇S", []),
    (None, []),
])
def test_another_child_with_a_kids_first_name_is_known_by_their_surnames_initial(text, others):
    assert namesakes_of(EEVI, text) == others


def test_an_initial_may_be_the_kids_own_when_the_setup_has_no_surname():
    assert namesakes_of(Kid(name="Eevi"), "Eevi S:n pipo") == []


def test_each_part_of_a_double_surname_has_an_initial_of_the_kids_own():
    kid = Kid(name="Harjanlehto-Salo Eevi", everyday_name="Eevi")

    assert namesakes_of(kid, "Eevi H:n, Eevi S:n ja Eevi K:n piirustus") == ["Eevi K:n äiti"]


@pytest.mark.parametrize("text, surnames", [
    ("Eevi Korhosen pipo jäi meille", ["Korhonen"]),
    ("Löytyikö Korhosen Eevin pipo?", ["Korhonen"]),
    ("Kiitos Eevi Korhoselle ja Eevi Mäki-Korhosellekin!", ["Korhonen", "Mäki-Korhonen"]),
    ("Eve Virtasella on synttärit", ["Virtanen"]),
    ("Ennen Eevin treenejä, Toinen Eevin lapanen, Huomisen Eevin peli, Hänen Eevinsä", []),   # ordinary words
    ("Eevi Ennen peliä, Eevi Punainen", []),
    ("Laura Nieminen Eevi lähtee klo 12", []),
    ("Eevi Monday? Eevi Sofia, Eevi Kiitos", []),
    ("Eevi Suomesta, Eevi Espooseen", []),              # places
    ("Eevi korhonen, Reevi Korhonen, Eevi\nKorhonen", []),
    ("Eevi Harjanlehdon pipo", []),
    (None, []),
])
def test_a_surname_beside_a_kids_first_name_is_found(text, surnames):
    assert surnames_beside(EEVI, text) == surnames


@pytest.mark.parametrize("kid", [Kid(name="Korhonen Eevi", everyday_name="Eevi"), Kid(name="Eevi Mäki-Korhonen"),
                                 Kid(name="Eevi Mäki", aliases=["Eevi Korhonen"])])
def test_a_surname_that_may_be_the_kids_own_is_no_one_elses(kid):
    assert surnames_beside(kid, "Eevi Korhosen pipo") == []


def test_an_initial_alone_in_a_senders_name_is_a_persons():
    assert namesakes_of(EEVI, "Eevi S", is_name=True) == ["Eevi S:n äiti"]


@pytest.mark.parametrize("kid, sender, shares", [
    (EEVI, "Pekka Harjanlehto", True),
    (EEVI, "Pekka Harjanlehto (Eevin isä)", True),
    (EEVI, "Harjanlehto", False),                 # a surname alone may be anyone's, such as a teacher's
    (EEVI, "Kati Maria", False),                  # the Kid's second name
    (EEVI, "Kati Salonen", False),
    (Kid(name="Eevi Harjanlehto"), "Pekka Harjanlehto", True),
    (Kid(name="Harjanlehto-Salo Eevi", everyday_name="Eevi"), "Pekka Salo", True),
    (Kid(name="Eevi"), "Pekka Harjanlehto", False),
    (EEVI, "", False),
])
def test_a_sender_with_the_kids_surname_is_told_from_the_others(kid, sender, shares):
    assert shares_surname(kid, sender) is shares


@pytest.mark.parametrize("text, alone", [
    ("Eevin luistimet jäi meille", True),
    ("Unohtuiko eevin pipo?", True),
    ("Eevis mössa", True),
    ("Eevi, Iida ja Otto tulevat", True),
    ("Eeville Kela-kortti mukaan", True),
    ("Eevi S:n pipo", False),
    ("EEVI S:n pipo", False),
    ("eevi h:n pipo", False),
    ("Eevi Salmisen pipo", False),
    ("Eevi Harjanlehdon pipo", False),
    ("Eevi  Harjanlehdon pipo", False),
    ("Eevi\u00a0Harjanlehdon pipo", False),
    ("Harjanlehdon Eevin pipo", False),
    ("Harjanlehto, Eevi", False),
    ("Eevi Harjanlehdon luistimet on meillä, Eevi unohti ne", False),
    ("Eevi ja Eevi S:kin on tervetulleita", False),
    ("Tervetuloa Eevi S, Eevi ja Iida!", False),
    ("Eevi S:n pipo jäi meille, Eevin lapaset myös", True),
    ("Iidan luistimet", False),
    ("Eevintien varrella", False),
    (None, False),
])
def test_a_first_name_is_alone_unless_the_text_says_which_child_it_means(text, alone):
    assert first_name_alone(EEVI, text, "Eevi") is alone


def test_a_short_first_name_and_one_that_is_also_a_word():
    assert first_name_alone(Kid(name="Bo Lind", aliases=["Nokki"]), "Bolla on pipo hukassa", "Bo")
    assert not first_name_alone(Kid(name="Bo Lind", aliases=["Nokki"]), "Nokin lapanen", "Bo")
    aino = Kid(name="Aino Virtanen")
    assert not first_name_alone(aino, "Perjantai on ainoa vapaa päivä", "Aino")
    assert first_name_alone(aino, "Onko Ainoa näkynyt?", "Aino")
