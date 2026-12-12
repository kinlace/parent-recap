"""What the hosted Agent Connector's sign-in (agent_oauth.py, #1153) says: its pages, in the
language the parent's browser asks for, and its two mails, in the Recipient's own language, in
Finnish, English or Chinese; any other language gets English, as the Brief relay's confirmation
mail does.

The pages are one phone-sized form each, with no script and nothing loaded from anywhere, as the
sign-up page is, so a Content-Security-Policy of `default-src 'none'` holds.
"""
from __future__ import annotations

from html import escape

LANGUAGES = ("en", "fi", "zh")

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "title": "Connect an AI agent to Parent Recap",
        "address_ask": "{client} wants to read your family's Parent Recap. Type the email address your family's "
                       "Brief comes to, and we'll mail it a code.",
        "address": "Email address",
        "send": "Send the code",
        "not_an_address": "That isn't an email address.",
        "code_ask": "If {address} gets a Parent Recap Brief, a 6-digit code is on its way to it. Type it here. "
                    "It works for 10 minutes.",
        "code": "Code",
        "next": "Continue",
        "wrong_code": "That code isn't right, or it has expired. Tries left: {left}.",
        "not_signed_up": "Not signed up to Parent Recap yet? Sign up at {url}",
        "password_ask": "{address} is Parent Recap's Demo Household, whose family and messages are made up. "
                        "Type its password.",
        "password": "Password",
        "wrong_password": "That password isn't right. Tries left: {left}.",
        "consent_ask": "Let {client} read your family's Parent Recap?",
        "consent_what": "{client} ({where}) will read the Briefs, messages and upcoming events Parent Recap "
                        "collected for your family in the last 30 days, with other families' names left out. "
                        "It can't change or send anything. What it reads goes to the company that runs it, "
                        "under your own terms with them.",
        "consent_how_long": "The connection lasts up to 30 days. We'll mail {address} a link that disconnects it.",
        "self_registered": "it named itself; Parent Recap hasn't checked who runs it",
        "allow": "Allow",
        "deny": "Don't allow",
        "stopped": "This connection can't go on: {why}. Start again from your AI agent.",
        "expired": "This page has expired. Start again from your AI agent.",
        "busy": "Too many tries from here. Wait an hour and start again from your AI agent.",
        "disconnect_ask": "Disconnect {client} from your family's Parent Recap?",
        "disconnect": "Disconnect",
        "disconnected": "Disconnected. {client} can't read your family's Parent Recap any more. "
                        "You can close this page.",
        "disconnect_gone": "This link doesn't work any more: the connection has ended or was disconnected already.",
        "code_subject": "Your Parent Recap code",
        "code_body": "Your code to connect an AI agent to your family's Parent Recap:\n\n{code}\n\n"
                     "Type it only if you just started connecting an agent yourself, on the page that asked for "
                     "this address. If you didn't, ignore this email: nobody gets in without the code. It works "
                     "for 10 minutes.\n\n"
                     "Nobody reads this address, so please don't reply.\n",
        "connected_subject": "An AI agent was connected to your Parent Recap",
        "connected_body": "{client} was just connected to your family's Parent Recap with a code mailed to "
                          "{address}. It can read the Briefs, messages and upcoming events Parent Recap collected "
                          "for the last 30 days, and can't change or send anything.\n\n"
                          "If this wasn't you, or to disconnect it, open this link and press Disconnect:\n{link}\n\n"
                          "Nobody reads this address, so please don't reply.\n",
    },
    "fi": {
        "title": "Yhdistä tekoälyavustaja Parent Recapiin",
        "address_ask": "{client} haluaa lukea perheesi Parent Recapia. Kirjoita sähköpostiosoite, johon perheesi "
                       "kooste tulee, niin lähetämme siihen koodin.",
        "address": "Sähköpostiosoite",
        "send": "Lähetä koodi",
        "not_an_address": "Tämä ei ole sähköpostiosoite.",
        "code_ask": "Jos osoitteeseen {address} tulee Parent Recapin kooste, sinne on tulossa 6-numeroinen koodi. "
                    "Kirjoita se tähän. Se toimii 10 minuuttia.",
        "code": "Koodi",
        "next": "Jatka",
        "wrong_code": "Koodi ei ole oikea tai se on vanhentunut. Yrityksiä jäljellä: {left}.",
        "not_signed_up": "Eikö perheesi vielä käytä Parent Recapia? Ota se käyttöön osoitteessa {url}",
        "password_ask": "{address} on Parent Recapin esittelyperhe, jonka tiedot ovat keksittyjä. Kirjoita sen salasana.",
        "password": "Salasana",
        "wrong_password": "Salasana ei ole oikea. Yrityksiä jäljellä: {left}.",
        "consent_ask": "Saako {client} lukea perheesi Parent Recapia?",
        "consent_what": "{client} ({where}) saa lukea koosteet, viestit ja tulevat tapahtumat, jotka Parent Recap "
                        "on kerännyt perheellesi viimeisten 30 päivän ajalta, ilman muiden perheiden nimiä. "
                        "Se ei voi muuttaa eikä lähettää mitään. Mitä se lukee, menee sitä ylläpitävälle "
                        "yritykselle sinun omin ehdoin.",
        "consent_how_long": "Yhteys kestää enintään 30 päivää. Lähetämme osoitteeseen {address} linkin, josta "
                            "sen voi katkaista.",
        "self_registered": "se nimesi itsensä; Parent Recap ei ole tarkistanut, kuka sitä ylläpitää",
        "allow": "Salli",
        "deny": "Älä salli",
        "stopped": "Yhdistäminen ei voi jatkua: {why}. Aloita alusta tekoälyavustajassasi.",
        "expired": "Tämä sivu on vanhentunut. Aloita alusta tekoälyavustajassasi.",
        "busy": "Liian monta yritystä täältä. Odota tunti ja aloita alusta tekoälyavustajassasi.",
        "disconnect_ask": "Katkaistaanko {client} perheesi Parent Recapista?",
        "disconnect": "Katkaise",
        "disconnected": "Katkaistu. {client} ei voi enää lukea perheesi Parent Recapia. Voit sulkea tämän sivun.",
        "disconnect_gone": "Tämä linkki ei enää toimi: yhteys on päättynyt tai katkaistu jo.",
        "code_subject": "Parent Recapin koodisi",
        "code_body": "Koodisi tekoälyavustajan yhdistämiseen perheesi Parent Recapiin:\n\n{code}\n\n"
                     "Kirjoita se vain, jos aloitit juuri itse avustajan yhdistämisen sivulla, joka kysyi tätä "
                     "osoitetta. Jos et aloittanut, voit jättää tämän viestin huomiotta: kukaan ei pääse sisään "
                     "ilman koodia. Se toimii 10 minuuttia.\n\n"
                     "Tätä osoitetta ei lueta, joten älä vastaa tähän viestiin.\n",
        "connected_subject": "Parent Recapiisi yhdistettiin tekoälyavustaja",
        "connected_body": "{client} yhdistettiin juuri perheesi Parent Recapiin koodilla, joka lähetettiin "
                          "osoitteeseen {address}. Se voi lukea koosteet, viestit ja tulevat tapahtumat, jotka "
                          "Parent Recap on kerännyt viimeisten 30 päivän ajalta, eikä se voi muuttaa eikä lähettää "
                          "mitään.\n\n"
                          "Jos et tehnyt tätä itse, tai haluat katkaista yhteyden, avaa tämä linkki ja paina "
                          "Katkaise:\n{link}\n\n"
                          "Tätä osoitetta ei lueta, joten älä vastaa tähän viestiin.\n",
    },
    "zh": {
        "title": "把 AI 助手连接到 Parent Recap",
        "address_ask": "{client} 想读取你家的 Parent Recap。请输入你家日报发到的邮箱地址，我们会给它发一个验证码。",
        "address": "邮箱地址",
        "send": "发送验证码",
        "not_an_address": "这不是一个邮箱地址。",
        "code_ask": "如果 {address} 收到 Parent Recap 日报，一个 6 位验证码正在发往这个地址。请在这里输入，10 分钟内有效。",
        "code": "验证码",
        "next": "继续",
        "wrong_code": "验证码不对，或者已经过期。还可以试 {left} 次。",
        "not_signed_up": "还没有开通 Parent Recap？请在这里开通：{url}",
        "password_ask": "{address} 是 Parent Recap 的演示家庭，里面都是虚构的数据。请输入它的密码。",
        "password": "密码",
        "wrong_password": "密码不对。还可以试 {left} 次。",
        "consent_ask": "允许 {client} 读取你家的 Parent Recap 吗？",
        "consent_what": "{client}（{where}）将能读取 Parent Recap 最近 30 天为你家收集的日报、消息和即将到来的活动，"
                        "其他家庭的名字不会给它。它不能修改或发送任何东西。它读到的内容会按你和它的运营公司之间的条款发给该公司。",
        "consent_how_long": "连接最长持续 30 天。我们会给 {address} 发一个可以断开连接的链接。",
        "self_registered": "名字是它自己报的，Parent Recap 没有核实是谁在运营它",
        "allow": "允许",
        "deny": "不允许",
        "stopped": "无法继续连接：{why}。请在你的 AI 助手里重新开始。",
        "expired": "这个页面已经过期。请在你的 AI 助手里重新开始。",
        "busy": "这里尝试的次数太多了。请等一个小时，再在你的 AI 助手里重新开始。",
        "disconnect_ask": "要断开 {client} 和你家 Parent Recap 的连接吗？",
        "disconnect": "断开",
        "disconnected": "已断开。{client} 不能再读取你家的 Parent Recap 了。现在可以关掉这个页面。",
        "disconnect_gone": "这个链接已经失效：连接已经结束或已经断开。",
        "code_subject": "你的 Parent Recap 验证码",
        "code_body": "把 AI 助手连接到你家 Parent Recap 的验证码：\n\n{code}\n\n"
                     "只有当你自己刚刚在要求输入这个地址的页面上开始连接助手时，才输入它。如果不是你，忽略这封邮件就好：没有验证码谁也进不来。"
                     "验证码 10 分钟内有效。\n\n"
                     "这个地址没有人看，请不要回复。\n",
        "connected_subject": "有一个 AI 助手连接到了你的 Parent Recap",
        "connected_body": "{client} 刚刚用发到 {address} 的验证码连接到了你家的 Parent Recap。它可以读取 Parent Recap "
                          "最近 30 天收集的日报、消息和即将到来的活动，不能修改或发送任何东西。\n\n"
                          "如果这不是你做的，或者你想断开连接，请打开下面的链接，然后点「断开」：\n{link}\n\n"
                          "这个地址没有人看，请不要回复。\n",
    },
}


def text(language: str | None) -> dict[str, str]:
    """The texts in `language`, or English."""
    return TEXT.get((language or "").split("-")[0].lower(), TEXT["en"])


def page_language(asked: str) -> str:
    """The page's language: the first of an OAuth `ui_locales` or an Accept-Language header's
    languages the pages have, else English."""
    for part in asked.replace(" ", ",").split(","):
        code = part.split(";")[0].strip().split("-")[0].lower()
        if code in LANGUAGES:
            return code
    return "en"


def page(language: str, body: str) -> str:
    """A whole page around `body`, which is HTML already escaped."""
    t = text(language)
    return f"""<!doctype html>
<html lang="{language}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{escape(t["title"])}</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 30rem; margin: 2rem auto; padding: 0 1rem;
       line-height: 1.5; color: #222; }}
input {{ font-size: 1.2rem; width: 100%; box-sizing: border-box; padding: .5rem; margin: .3rem 0 1rem; }}
button {{ font-size: 1.1rem; padding: .6rem 1.2rem; margin: 0 .5rem .5rem 0; }}
.error {{ color: #a00; }}
</style>
</head>
<body>
<h1>{escape(t["title"])}</h1>
{body}
</body>
</html>
"""


def form(fields: dict[str, str], inner: str, action: str = "") -> str:
    """A form posting to `action` (this page when empty) with `fields` hidden."""
    hidden = "".join(f'<input type="hidden" name="{escape(k)}" value="{escape(v)}">' for k, v in fields.items())
    target = f' action="{escape(action)}"' if action else ""
    return f'<form method="post"{target}>{hidden}{inner}</form>'


def signup_line(language: str, url: str) -> str:
    """The code page's line for a parent whose family isn't signed up yet: where to sign up."""
    before, _, after = text(language)["not_signed_up"].partition("{url}")
    return f'<p>{escape(before)}<a href="{escape(url)}">{escape(url)}</a>{escape(after)}</p>'


def para(value: str, error: bool = False) -> str:
    kind = ' class="error"' if error else ""
    return f"<p{kind}>{escape(value)}</p>"
