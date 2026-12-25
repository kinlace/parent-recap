"""The AI filter on its own, as another tool could call it: a list of messages in, the masked
messages and their placeholders out, and a separate step that puts the real values back in a reply.
The evening run's use of it is in test_nightly_placeholders.py."""
from __future__ import annotations

import copy
import json

import pytest

from family_brief import ai_filter

MESSAGES = [
    {"external_id": "g-1", "sender": "Maija Opettaja <maija.opettaja@kilo.example.fi>",
     "body": "Sign up at https://forms.kilo.example.fi/retki?id=42 or call 040 123 4567. "
             "Questions to maija.opettaja@kilo.example.fi.",
     "url": "https://mail.google.com/mail/u/0/#search/rfc822msgid:abc@kilo.example.fi"},
    {"external_id": "wa-1", "sender": "Anna", "body": "Text me on +358 50 765 4321, or see www.kilo-fc.fi.",
     "metadata": {"student_number": "7731905"}},
]
WORDS = {"phone": "a phone number", "email": "an email address", "link": "a link"}


def test_a_list_of_messages_gets_placeholders_that_a_reply_turns_back_into_the_values():
    before = copy.deepcopy(MESSAGES)

    masked, placeholders = ai_filter.mask(MESSAGES, drop=("url", "student_number"))

    sent = json.dumps(masked, ensure_ascii=False)
    for value in ("maija.opettaja@kilo.example.fi", "forms.kilo.example.fi", "040 123 4567",
                  "+358 50 765 4321", "kilo-fc.fi", "mail.google.com", "7731905"):
        assert value not in sent
    assert masked == [
        {"external_id": "g-1", "sender": "Maija Opettaja <⟦E1⟧>",
         "body": "Sign up at ⟦L1⟧ or call ⟦P1⟧. Questions to ⟦E1⟧."},
        {"external_id": "wa-1", "sender": "Anna", "body": "Text me on ⟦P2⟧, or see ⟦L2⟧.", "metadata": {}},
    ]
    assert MESSAGES == before

    reply = {"what": "Call ⟦P1⟧ or sign up at ⟦L1⟧", "refs": ["g-1"]}
    assert ai_filter.restore(reply, placeholders, WORDS) == {
        "what": "Call 040 123 4567 or sign up at https://forms.kilo.example.fi/retki?id=42", "refs": ["g-1"]}


# ── People's names (#191)

PERSON_WORDS = {**WORDS, "person": "someone"}


def people(*names: str, keep: tuple[str, ...] = ()) -> ai_filter.Placeholders:
    """Placeholders that know tonight's people, as the fields that name them give them."""
    placeholders = ai_filter.Placeholders()
    placeholders.add_people(names, keep_names=keep)
    return placeholders


def masked_text(placeholders: ai_filter.Placeholders, text: str) -> str:
    return ai_filter.mask({"body": text}, placeholders)[0]["body"]


def test_a_full_name_its_parts_and_their_finnish_case_forms_are_one_person():
    placeholders = people("Maija Virtanen")

    assert masked_text(placeholders, "Maija Virtanen kirjoitti. Kerro Maijalle, että Maijan lupalappu "
                                     "puuttuu. Virtasen tunnilla Maijaa ei näkynyt.") == \
        "⟦N1⟧ kirjoitti. Kerro ⟦N1⟧:lle, että ⟦N1⟧:n lupalappu puuttuu. ⟦N1⟧:n tunnilla ⟦N1⟧:a ei näkynyt."


def test_a_name_whose_finnish_stem_changes_is_found_in_its_case_forms():
    placeholders = people("Pekka Niemi", "Daniel Laine", "Markus Lahti", "Satu Mäki")

    assert masked_text(placeholders, "Pekan ja Niemen, Danielille ja Laineelle, Markuksen ja Lahden, "
                                     "Sadun ja Mäen. Niemestä ja Pekkaa.") == \
        "⟦N1⟧:n ja ⟦N1⟧:n, ⟦N2⟧:lle ja ⟦N2⟧:lle, ⟦N3⟧:n ja ⟦N3⟧:n, ⟦N4⟧:n ja ⟦N4⟧:n. ⟦N1⟧:stä ja ⟦N1⟧:a."


def test_a_reply_that_copies_the_placeholders_gets_back_exactly_the_text_they_stood_for():
    # Ville Virtanen, Maria and the spring party Kevät juhla are no one on tonight's list, but a
    # listed name's part or case form matches them.
    placeholders = people("Maija Virtanen", "Mari Korhonen", "Kevät Lehto", "Pekka Niemi", "Markus Lahti",
                          "Satu Mäki", "Daniel Laine", "Anna Ranta")
    text = ("Maija Virtanen kirjoitti, että Ville Virtanen ja Virtasta. Maria ja Marille. Kevät juhla on "
            "Lehdon talossa. Niemen ja Lahden, Laineen ja Mäen, Rannan ja Sadun, Markuksen ja Pekan.")

    masked = masked_text(placeholders, text)

    for name in ("Virta", "Mari", "Kevät", "Lehdo", "Nieme", "Lahde", "Laine", "Mäen", "Ranna", "Sadun",
                 "Markuk", "Pekan"):
        assert name not in masked
    assert ai_filter.restore({"text": masked}, placeholders, PERSON_WORDS) == {"text": text}


def test_a_form_the_text_never_had_is_made_from_the_name_as_the_text_wrote_it():
    placeholders = people("Maija Virtanen", "Pekka Korpela", "Daniel")
    masked_text(placeholders, "Maija tulee. Virtasen kanssa. Pekalle kiitos. Danielin reppu.")
    reply = {"text": "⟦N1⟧:lle ja ⟦N1⟧:kin. ⟦N2⟧ tulee, ⟦N2⟧:n reppu. ⟦N3⟧ ja ⟦N3⟧:lle.",
             "zh": "请回复⟦N2⟧"}

    # From the name as the text wrote it without an ending (Maija), or else the shortest name
    # listed (Pekka, Daniel), never a full name the text didn't have. An ending joins a vowel, a
    # kk, pp or tt before the last vowel takes its weak stem, and the colon stays after any other
    # consonant, where the right form would need the name's own stem.
    assert ai_filter.restore(reply, placeholders, PERSON_WORDS) == {
        "text": "Maijalle ja Maijakin. Pekka tulee, Pekan reppu. Daniel ja Daniel:lle.",
        "zh": "请回复Pekka"}
    # Only a Finnish case ending joins the name: other text after a colon stays as written.
    assert ai_filter.restore({"text": "Ask ⟦N1⟧:she knows. ⟦N1⟧: 040"}, placeholders, PERSON_WORDS) == \
        {"text": "Ask Maija:she knows. Maija: 040"}


def test_an_ending_put_back_follows_the_names_vowel_harmony():
    # The model sees no vowels in a placeholder, so it may pick either form of an ending (#1118).
    placeholders = people("Maija Virtanen", "Mimi Mäkelä", "Leo Mäkiaho", "Daniel")
    masked_text(placeholders, "Maija, Mimi ja Leo tulevat.")
    reply = {"text": "⟦N1⟧:ltä ja ⟦N1⟧:ssä, ⟦N2⟧:lta ja ⟦N2⟧:kaan, ⟦N3⟧:llä ja ⟦N3⟧:stä, ⟦N4⟧:llä."}

    assert ai_filter.restore(reply, placeholders, PERSON_WORDS) == {
        "text": "Maijalta ja Maijassa, Mimiltä ja Mimikään, Leolla ja Leosta, Daniel:lla."}


def test_a_case_the_text_had_comes_back_as_written_whichever_vowels_the_model_picks():
    placeholders = people("Pekka Niemi", "Daniel")
    masked_text(placeholders, "Kysy Niemeltä tai Danielilta.")

    assert ai_filter.restore({"text": "⟦N1⟧:lta ja ⟦N2⟧:ltä"}, placeholders, PERSON_WORDS) == \
        {"text": "Niemeltä ja Danielilta"}


@pytest.mark.parametrize("name, ending, written", [
    ("Virtanen", "ltä", "Virtaselta"),
    ("Virtanen", "ä", "Virtasta"),
    ("Mäkelä", "lta", "Mäkelältä"),
    ("Mäkiaho", "llä", "Mäkiaholla"),           # the last part of a compound decides
    ("Ahomäki", "lla", "Ahomäkillä"),
    ("Maija Mimi", "lta", "Maija Mimiltä"),     # and the last name of a full one
    ("Mimi", "kin", "Mimikin"),
    ("李明", "ltä", "李明:ltä"),                 # no vowels to go by: as the model wrote it
])
def test_inflected_gives_the_ending_in_the_names_vowel_harmony(name, ending, written):
    assert ai_filter.inflected(name, ending) == written


def test_names_inside_chinese_text_with_no_spaces_are_masked_and_come_back():
    # A Latin name, a WhatsApp name with the pupil's name before 妈妈, and a surname before 老师.
    placeholders = people("Maija Virtanen", "李明妈妈", "王老师")
    text = "请联系Maija老师，李明今天没来。王老师说周五考试，Virtanen老师也同意。王子的故事不考。"

    masked = masked_text(placeholders, text)

    assert masked == "请联系⟦N1⟧老师，⟦N2⟧今天没来。⟦N3⟧老师说周五考试，⟦N1⟧老师也同意。王子的故事不考。"
    assert masked_text(placeholders, "李明妈妈：明天带雨衣") == "⟦N2⟧妈妈：明天带雨衣"
    reply = {"text": "⟦N3⟧老师说⟦N2⟧周五考试，问⟦N1⟧"}
    assert ai_filter.restore(reply, placeholders, PERSON_WORDS) == {"text": "王老师说李明周五考试，问Maija"}
    assert ai_filter.restore({"text": masked}, placeholders, PERSON_WORDS) == {"text": text}


def test_a_three_character_chinese_name_is_also_masked_by_its_given_name():
    placeholders = people("王小明妈妈", "李伟")
    text = "小明今天没来，王小明的作业在李伟那里。伟大的老师和小李都在。"

    masked = masked_text(placeholders, text)

    assert masked == "⟦N1⟧今天没来，⟦N1⟧的作业在⟦N2⟧那里。伟大的老师和小李都在。"
    assert ai_filter.restore({"text": masked}, placeholders, PERSON_WORDS) == {"text": text}


def test_only_the_nights_people_are_masked_so_a_word_that_is_a_name_elsewhere_stays():
    text = "Onni ja Toivo tulevat. Toivon, että sää on hyvä, ja onnea matkaan! toivo on suuri."

    assert masked_text(people("Maija Virtanen"), text) == text
    # Toivo is a parent in tonight's WhatsApp group: the name goes, in its case forms too (a
    # capital Toivon starting a sentence may be the verb, and goes as well), and the lower-case
    # word for hope stays.
    placeholders = people("Toivo Mäkelä")
    masked = masked_text(placeholders, text)
    assert masked == "Onni ja ⟦N1⟧ tulevat. ⟦N1⟧:n, että sää on hyvä, ja onnea matkaan! toivo on suuri."
    # Copied back, each one is the word the text had.
    assert ai_filter.restore({"text": masked}, placeholders, PERSON_WORDS) == {"text": text}


def test_the_households_own_names_stay_and_a_part_two_people_share_is_a_person_of_its_own():
    # Mia is the Household's Kid, and a teacher and a parent are both called Maija.
    placeholders = people("Mia Virtanen", "Mia", "Maija Korhonen", "Maija Laine", "Kilo School",
                          keep=("Mia", "米娅", "Kilo School", "3B"))
    text = "Mia Virtanen kertoi, että Mia ja Mian luokka 3B (Kilo School) lähtevät. Maija Korhonen ja " \
           "Maija Laine tulevat, Maijalle kiitos. 米娅很开心。Virtasen tunti."

    assert masked_text(placeholders, text) == \
        "⟦N1⟧ kertoi, että Mia ja Mian luokka 3B (Kilo School) lähtevät. ⟦N2⟧ ja ⟦N3⟧ tulevat, " \
        "⟦N4⟧:lle kiitos. 米娅很开心。⟦N1⟧:n tunti."
    reply = {"text": "⟦N4⟧:lle ja ⟦N1⟧:lle kiitos"}
    assert ai_filter.restore(reply, placeholders, PERSON_WORDS) == {"text": "Maijalle ja Mia Virtaselle kiitos"}


def test_a_kids_name_in_a_finnish_case_form_stays_when_a_third_partys_name_has_that_form():
    # The Kid is Leo, and a pupil in the class is Leon Mäkinen.
    placeholders = people("Leon Mäkinen", "Pekka", keep=("Leo", "Pekka Virtanen", "Pekka"))
    text = "Leon synttärit ovat lauantaina, Leolle kiitos. Leon Mäkinen ja Mäkisen äiti tulevat. Pekan reppu."

    assert masked_text(placeholders, text) == \
        "Leon synttärit ovat lauantaina, Leolle kiitos. ⟦N1⟧ ja ⟦N1⟧:n äiti tulevat. Pekan reppu."


def test_a_role_or_label_stays_beside_the_placeholder_and_an_organisation_is_no_person():
    senders = ["Opettaja Virtanen", "Terveydenhoitaja", "Anna (piano)", "Eetun äiti", "Parent rep",
               "Espoon kaupunki", "Kilonkoulu", "中文学校", "Info <info@kilo.example.fi>"]
    placeholders = people(*senders)

    assert [masked_text(placeholders, s) for s in senders] == [
        "Opettaja ⟦N1⟧", "Terveydenhoitaja", "⟦N2⟧ (piano)", "⟦N3⟧:n äiti", "Parent rep",
        "Espoon kaupunki", "Kilonkoulu", "中文学校", "Info <⟦E1⟧>"]
    assert masked_text(placeholders, "Eetu ja Virtanen") == "⟦N3⟧ ja ⟦N1⟧"


def test_a_sender_with_an_organisation_keeps_its_person_and_an_organisation_alone_is_no_one():
    senders = ["Maija Virtanen, Kilon koulu", "Juha Lahtinen Espoon kaupunki", "中文学校王老师", "Korpela, Anna",
               "Espoo Music Institute <info@emi.example.fi>", "Kide Science <hello@kide.example.com>", "Kilo FC",
               "Kilon koulu tiedottaa"]
    placeholders = people(*senders)

    assert [masked_text(placeholders, s) for s in senders] == [
        "⟦N1⟧, Kilon koulu", "⟦N2⟧ Espoon kaupunki", "中文学校⟦N3⟧老师", "⟦N4⟧, ⟦N4⟧",
        "Espoo Music Institute <⟦E1⟧>", "Kide Science <⟦E2⟧>", "Kilo FC", "Kilon koulu tiedottaa"]
    text = "Espoossa on Music lesson ja Science fair. Kilo pelaa. Anna Korpela ja Juhalle."
    assert masked_text(placeholders, text) == \
        "Espoossa on Music lesson ja Science fair. Kilo pelaa. ⟦N4⟧ ja ⟦N2⟧:lle."


def test_a_person_placeholder_written_another_way_gets_the_name_and_one_beyond_repair_a_word():
    placeholders = people("Maija Virtanen", "Anna Korpela")
    masked_text(placeholders, "Huone N1 on auki")  # the night's own text has an N1
    reply = {"text": "Vastaa [N2]:lle, ⟦ n 1 ⟧:lle ja ⟦Ν2⟧:n äidille, ei ⟦N9⟧:lle. Huone (N1) on auki.",
             "zh": "请回复【Ｎ２】和⟦N7⟧"}

    assert ai_filter.restore(reply, placeholders, {**PERSON_WORDS, "person": "henkilö"}) == {
        "text": "Vastaa Annalle, Maijalle ja Annan äidille, ei henkilölle. Huone (N1) on auki.",
        "zh": "请回复Anna和henkilö"}
    assert placeholders.lost == 2  # ⟦N9⟧ and ⟦N7⟧, which the eval counts against the model


@pytest.mark.parametrize("reply, restored", [
    ("Kysy ⟦N1⟧:ltä", "Kysy Maijalta"),      # back vowels: the model's ä becomes a
    ("⟦N1⟧:ssä", "Maijassa"),
    ("⟦N1⟧:kään", "Maijakaan"),
    ("⟦N2⟧:lta", "Mimiltä"),                 # only e and i: the model's a becomes ä
    ("⟦N3⟧:ltä", "Virtaselta"),              # a -nen name with back vowels
    ("⟦N4⟧:lta", "Mäkelältä"),
])
def test_a_case_ending_put_back_follows_the_names_vowel_harmony(reply, restored):
    # The model sees only the placeholder, with no vowels to go by (#1118).
    placeholders = people("Maija", "Mimi", "Virtanen", "Mäkelä")
    masked_text(placeholders, "Maija, Mimi, Virtanen ja Mäkelä.")

    assert ai_filter.restore({"text": reply}, placeholders, PERSON_WORDS) == {"text": restored}


# ── Bank accounts and labelled names (a parent's own archive, 2026-12-23)

def test_a_bank_account_becomes_a_placeholder_that_the_reply_turns_back():
    text = "Pankkitili/bank transfer:\nEsimerkkipankki\nFI21 1234 5600 0007 85\nor FI2112345600000785"

    masked, placeholders = ai_filter.mask({"body": text})

    assert masked["body"] == "Pankkitili/bank transfer:\nEsimerkkipankki\n⟦A1⟧\nor ⟦A2⟧"
    reply = {"what": "Pay to ⟦A1⟧"}
    assert ai_filter.restore(reply, placeholders, {**PERSON_WORDS, "bank account": "a bank account"}) == {
        "what": "Pay to FI21 1234 5600 0007 85"}


@pytest.mark.parametrize("text", [
    "fi21 1234 5600 0007 85",                      # in small letters
    "FI21\u00a01234\u00a05600\u00a00007\u00a085",    # with non-breaking spaces, copied from a web page
    "FI21-1234-5600-0007-85",
    "FI 21 1234  5600 0007 85",
    "DE89 3704 0044 0532 0130 00",
    "GB82 WEST 1234 5698 7654 32",
    "SE45 5000 0000 0583 9825 7466.",
])
def test_a_bank_account_is_masked_however_it_is_spaced_or_written(text):
    placeholders = ai_filter.Placeholders()
    masked = masked_text(placeholders, text)

    assert masked.rstrip(".") == "⟦A1⟧"
    assert placeholders.restore_text(masked, {}) == text


@pytest.mark.parametrize("text", [
    "Team P2017 plays at 10",                  # a team's code
    "Room AB12 CDEF",                          # too few digits for an account
    "Viitenumero: RF18 5390 0754 7034",        # a payment reference, which a parent pays with
    "Order SE12 3456 7890 1234",               # a code whose check digits are no account's
])
def test_a_code_that_only_looks_like_a_bank_account_stays(text):
    assert masked_text(ai_filter.Placeholders(), text) == text


def test_a_phone_number_that_starts_like_a_bank_account_is_a_phone_number():
    assert masked_text(ai_filter.Placeholders(), "Bel juf op 06-12345678.") == "Bel juf op ⟦P1⟧."


def test_a_language_level_in_brackets_in_the_reply_stays():
    placeholders = ai_filter.Placeholders()
    masked_text(placeholders, "Kielivalinta perjantaihin")

    assert placeholders.restore_text("Kielet [A2] ja 【A1】 (B1)", {"bank account": "a bank account"}) == \
        "Kielet [A2] ja 【A1】 (B1)"


@pytest.mark.parametrize("text, expected", [
    # Wilma's exam list gives its teacher on a line of their own
    ("Subject: Music\nExam: Rhythm\nTeacher: Ilmari Esimerkki", ["Teacher Ilmari Esimerkki"]),
    ("Opettaja: Ilmari Esimerkki", ["Teacher Ilmari Esimerkki"]),
    # A class's payment details give the holder of the account
    ("MobilePay: 1234AB\nFI21 1234 5600 0007 85\nSaaja/receiver: Kaisa Malli-Testinen", ["Kaisa Malli-Testinen"]),
    ("Maksunsaaja: Kaisa Malli", ["Kaisa Malli"]),
    ("收款人：王小明", ["王小明"]),
    ("Coach: Pekka Testinen", ["Coach Pekka Testinen"]),
    # A label that names no person, or more than a name after it
    ("Subject: Music", []),
    ("Exam: Rhythm Test", []),
    ("Contact: call 040 123 4567 after six", []),
    ("Teacher: will tell you tomorrow", []),
    ("Viestiksi/Message:\n Leipomo, lapsen nimi", []),
    # Other ways to write the label, and an email's line ends
    ("Opettaja: Ilmari Esimerkki\r\nAika: 9.00", ["Teacher Ilmari Esimerkki"]),
    ("Opettaja - Ilmari Esimerkki", ["Teacher Ilmari Esimerkki"]),
    ("**Opettaja:** Ilmari Esimerkki", ["Teacher Ilmari Esimerkki"]),
    ("Teacher: Ilmari Esimerkki (5B)", ["Teacher Ilmari Esimerkki"]),
    ("Luokanvalvoja: Ilmari Esimerkki", ["Teacher Ilmari Esimerkki"]),
    ("Tilin omistaja: Kaisa Malli", ["Kaisa Malli"]),
    ("Betalningsmottagare: Åsa Öberg", ["Åsa Öberg"]),
    ("班主任：王小明", ["Teacher 王小明"]),
    # Words after a label that are no one's name
    ("Lärare: Ingen Undervisning", []),
    ("Opettaja: Sijainen", []),
    ("Teacher: All", []),
    ("Teacher: TBA", []),
    ("Contact: Wilma", []),
    ("联系人：班主任", []),
    ("老师：下周再说", []),
    ("Huom - Tärkeä Asia", []),
])
def test_the_people_a_text_names_after_a_label_are_found(text, expected):
    assert ai_filter.labelled_people(text) == expected


def test_a_labelled_teacher_is_masked_with_the_rest_of_the_nights_people():
    body = "Subject: Music\nTeacher: Ilmari Esimerkki"
    placeholders = people(*ai_filter.labelled_people(body))

    assert masked_text(placeholders, body) == "Subject: Music\nTeacher: ⟦N1⟧"


# ── A child's name before a family word (#1365, option C)

@pytest.mark.parametrize("text, expected", [
    ("Eetun äiti tuo pullaa perjantaina", ["Eetun äiti"]),
    ("Kiitos Eetun äidille ja Ainon isälle!", ["Eetun äiti", "Ainon äiti"]),
    ("ja Eetu Virtasen äiti soitti", ["Eetu Virtasen äiti"]),
    ("Eetu's mum is bringing buns", ["Eetu's mum"]),
    ("Thanks to Aino's dad and Eetu's parents", ["Aino's mum", "Eetu's mum"]),
    ("Eetus mamma tar med bullar", ["Eetu's mum"]),
    ("Ainos pappa kör", ["Aino's mum"]),
    ("小明妈妈说明天带水果", ["小明妈妈"]),
    ("谢谢小红的爸爸！", []),           # after another Chinese word: where the name starts is unknown
    ("小红的爸爸带了水果", ["小红爸爸"]),
    # A capitalised word at a sentence's start isn't taken as a first name before the child's
    ("Tänään Eetun äiti soitti", ["Eetun äiti"]),
    # Pronouns, words for any child, places and days are no child's name
    ("Tänään äiti tulee hakemaan", []),
    ("Kun isä tulee, soittakaa", []),
    ("Lapsen äiti tai isä allekirjoittaa", []),
    ("Hänen äitinsä soitti", []),
    ("Suomen äidit ja isät", []),
    ("Opettajan äiti", []),
    ("Everyone's parents should sign", []),
    ("Mother's Day is on Sunday", []),
    ("Children's parents meet at six", []),
    ("Hans mamma kommer", []),
    ("Barnets vårdnadshavare", []),
    ("请各位家长注意", []),
    ("孩子妈妈请注意", []),
    ("一年级家长会", []),
    ("我妈妈说", []),
    # A child named without a family word is not found
    ("Eetu forgot his hat", []),
])
def test_a_childs_name_is_found_before_a_family_word(text, expected):
    assert ai_filter.named_children(text) == expected


def test_a_child_named_before_a_family_word_is_masked_everywhere_in_the_night_and_put_back():
    night = ["Eetus mamma tar med bullar.", "Kiitos Eetun äidille! Eetu ja Harry pelaavat.", "Eetulle myös kiitos"]
    placeholders = people(*(n for text in night for n in ai_filter.named_children(text)), keep=("Harry",))

    masked = [masked_text(placeholders, text) for text in night]

    assert masked == ["⟦N1⟧s mamma tar med bullar.", "Kiitos ⟦N1⟧:n äidille! ⟦N1⟧ ja Harry pelaavat.",
                      "⟦N1⟧:lle myös kiitos"]
    assert [placeholders.restore_text(text, {}) for text in masked] == night


def test_the_households_own_kid_before_a_family_word_stays():
    placeholders = people(*ai_filter.named_children("Harryn äiti here"), keep=("Harry",))

    assert masked_text(placeholders, "Harryn äiti here, Harry is ill") == "Harryn äiti here, Harry is ill"


@pytest.mark.parametrize("sender, names", [
    ("Minttu (Iida 3B)", ["Iida's mum"]),
    ("Minttu (Iida, 3 B)", ["Iida's mum"]),
    ("Minttu (3B Iida)", ["Iida's mum"]),
    ("Minttu (Iida Korhonen 3B:n äiti)", ["Iida Korhonen's mum"]),
    ("Minttu / Iida 3b ja Otto 1A", ["Iida's mum", "Otto's mum"]),
    ("Minttu (小明 3B)", ["小明妈妈"]),
    ("Minttu (Iidan äiti 3B), Kati (Eetus mamma, 3B)", []),    # named_children has them
    ("Minttu (Luokka 3B), Anna (Year 3B), Ville (Eskari 1A)", []),
    ("Class 3B parents | Kilonkoulu 3B | Opettaja 3B | 三年级 3B", []),
    ("Coach Pekka P2017, FC Kilo 2017, Laura (Espoo 3)", []),   # a team's year, a place
    ("Minttu (Iida)", []),                                     # may be anything, such as (Piano)
    (None, []),
])
def test_a_child_with_a_class_in_a_senders_name_is_named(sender, names):
    assert ai_filter.children_by_class(sender) == names


@pytest.mark.parametrize("word, known", [("Annen", True), ("Susannen", False), ("Korhonen", True), ("Nieminen", False)])
def test_a_case_form_of_someones_name_is_theirs(word, known):
    assert ai_filter.names_already(word, ["Anne", "Laura Korhonen <laura@example.com>", "Kilon koulu"]) is known


def test_another_child_with_a_kids_first_name_is_a_person_of_their_own_and_the_kid_stays():
    night = ["Eevi S:n pipo on hukassa", "Eevi ja Eevi S. tulevat", "Eevin takki"]
    placeholders = people(*ai_filter.namesakes(night[0], "Eevi", {"H"}), keep=("Eevi", "Eevi Harjanlehto"))

    masked = [masked_text(placeholders, text) for text in night]

    assert masked == ["⟦N1⟧:n pipo on hukassa", "Eevi ja ⟦N1⟧. tulevat", "Eevin takki"]
    assert [placeholders.restore_text(text, {}) for text in masked] == night


def test_the_initial_of_another_child_with_a_kids_first_name_is_no_ones_name_on_its_own():
    """A shop, a shirt size, a class and a line that starts with the letter stay as they are."""
    text = "S-market, koko S, 4S, Iida S, Eevi S-marketissa, Eevi\nS on kokoni"
    placeholders = people(*ai_filter.namesakes("Eevi S:n pipo", "Eevi", {"H"}), keep=("Eevi",))

    assert masked_text(placeholders, text) == text
    assert masked_text(placeholders, "Eevi S tulee") == "⟦N1⟧ tulee"
