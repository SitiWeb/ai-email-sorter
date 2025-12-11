import os
import re
import json
from dataclasses import dataclass
from typing import Optional
import pprint
import requests
from dotenv import load_dotenv
from category_config import (
    format_categories_for_prompt,
    get_category_definitions,
)


@dataclass
class EmailForClassification:
    from_name: Optional[str]
    from_email: Optional[str]
    subject: Optional[str]
    headers_raw: Optional[str]
    body_snippet: str  # ruwe body; wordt intern opgeschoond en ingekort


# Dynamische categorieën uit configuratiebestand
CATEGORY_DEFINITIONS = get_category_definitions()
VALID_CATEGORIES = {cat.tag for cat in CATEGORY_DEFINITIONS}
CATEGORY_PROMPT_BLOCK = format_categories_for_prompt(CATEGORY_DEFINITIONS)


def load_llm_config():
    load_dotenv()

    base_url = os.getenv("LLM_BASE_URL")
    model = os.getenv("LLM_MODEL")
    api_key = os.getenv("LLM_API_KEY", "").strip() or None

    missing = [name for name, value in [
        ("LLM_BASE_URL", base_url),
        ("LLM_MODEL", model),
    ] if not value]

    if missing:
        raise RuntimeError(
            f"Ontbrekende LLM-config in .env: {', '.join(missing)}"
        )

    return {
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }


def clean_body(text: str) -> str:
    """
    Maak de body zo schoon mogelijk:
    - verwijder CSS, style-blokken
    - strip HTML-tags
    - knip alles weg vanaf unsubscribe/uitschrijven/afmelden
    - haal boilerplate/footers/unsubscribe weg
    - normaliseer whitespace
    """

    if not text:
        return ""

    # 0. Eerst alles naar str
    text = str(text)

    # 1. CSS / style-blokken verwijderen
    text = re.sub(r'@media[^{]+{[^}]+}', ' ', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<style.*?>.*?</style>', ' ', text, flags=re.DOTALL | re.IGNORECASE)

    # 2. HTML-tags strippen
    text = re.sub(r'<[^>]+>', ' ', text)

    # 3. Afknippen vanaf typische unsubscribe-markers
    cut_markers = [
        "uitschrijven",
        "unsubscribe",
        "afmelden",
        "nooit meer meldingen",
        "no longer wish to receive",
    ]
    lower_text = text.lower()
    cut_pos = len(text)
    for marker in cut_markers:
        idx = lower_text.find(marker)
        if idx != -1 and idx < cut_pos:
            cut_pos = idx
    text = text[:cut_pos]

    # 4. Veelvoorkomende boilerplate/footers
    boilerplate_patterns = [
        r"dit is een automatische e-?mail.*?$",
        r"do not reply.*?$",
        r"please do not reply.*?$",
        r"privacybeleid.*?$",
        r"disclaimer.*?$",
        r"algemene voorwaarden.*?$",
        r"voorwaarden.*?$",
        r"veelgestelde vragen.*?$",
        r"contact met .*?$",
    ]
    for pattern in boilerplate_patterns:
        text = re.sub(pattern, ' ', text, flags=re.IGNORECASE | re.DOTALL)

    # 5. URLs weghalen (meestal niet relevant voor categorie)
    text = re.sub(r'https?://\S+', ' ', text, flags=re.IGNORECASE)

    # 6. Overmatige whitespace normaliseren
    text = text.replace('\r', '\n')
    # meerdere lege regels -> één
    text = re.sub(r'\n\s*\n+', '\n', text)
    # tabs/spaces normaliseren
    text = re.sub(r'[ \t]+', ' ', text)
    # opnieuw alle whitespace tot spaties reduceren, dan trimmen
    text = re.sub(r'\s+', ' ', text).strip()

    return text


def clean_headers(headers_raw: Optional[str]) -> str:
    """
    Filter headers: alleen de meest relevante regels behouden en hard truncaten.
    Zo voorkom je dat alle Received-/DKIM-/SES-troep meegaat naar het model.
    """

    if not headers_raw:
        return ""

    lines = str(headers_raw).splitlines()

    keep_prefixes = (
        "From:",
        "To:",
        "Subject:",
        "Date:",
        "Reply-To:",
        "List-Unsubscribe:",
        "Return-Path:",
    )

    filtered: list[str] = []
    for line in lines:
        line_stripped = line.strip()
        if any(line_stripped.startswith(p) for p in keep_prefixes):
            filtered.append(line_stripped)
        # Houd het kort: max 15 regels
        if len(filtered) >= 15:
            break

    result = "\n".join(filtered)
    # Nog even korter maken als het echt uit de hand loopt
    if len(result) > 1000:
        result = result[:1000]

    return result


def build_prompt(email: EmailForClassification) -> str:
    # Body eerst cleanen en dan tot 2500 chars beperken
    cleaned_body = clean_body(email.body_snippet or "")[:2500]
    cleaned_headers = clean_headers(email.headers_raw)

    return f"""
You are an email triage assistant.

Classify the following email into EXACTLY ONE of these categories:

{CATEGORY_PROMPT_BLOCK}

Rules:
- Output ONLY a compact JSON object on a single line.
- Format: {{"category": "SPAM", "reason": "short explanation"}}
- The "category" MUST be one listed above.
- Keep "reason" short (1–2 sentences).
- Do NOT add any extra text before or after the JSON.

Email metadata and content:

From name: {email.from_name or ""}
From email: {email.from_email or ""}
Subject: {email.subject or ""}

Selected headers (short, cleaned):
{cleaned_headers}

Body snippet (first 2500 cleaned characters):
\"\"\"{cleaned_body}\"\"\"
""".strip()


def call_llm(prompt: str, config: dict) -> str:
    headers = {
        "Content-Type": "application/json",
    }
    if config["api_key"]:
        headers["Authorization"] = f"Bearer {config['api_key']}"

    payload = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": "You are a precise email classification assistant."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": 64,
    }

    pprint.pprint(payload)

    resp = requests.post(config["base_url"], headers=headers, json=payload, timeout=300)
    resp.raise_for_status()

    pprint.pprint(resp.json())

    data = resp.json()
    content = data["choices"][0]["message"]["content"]

    return content.strip()


def parse_llm_response(raw_response: str) -> dict:
    try:
        obj = json.loads(raw_response)
    except json.JSONDecodeError:
        return {"category": "SPAM", "reason": "Invalid JSON from model"}

    category = str(obj.get("category", "")).upper().strip()
    reason = str(obj.get("reason", "")).strip() or "No reason provided"

    if category not in VALID_CATEGORIES:
        category = "SPAM"

    return {"category": category, "reason": reason}


def classify_email(email: EmailForClassification) -> dict:
    config = load_llm_config()
    prompt = build_prompt(email)
    raw_response = call_llm(prompt, config)
    return parse_llm_response(raw_response)


if __name__ == "__main__":
    example_email = EmailForClassification(
        from_name="Duolingo",
        from_email="hello@duolingo.com",
        subject="Sven wacht op je. Bescherm je Vriendenreeks!",
        headers_raw="From: Duolingo <hello@duolingo.com>\nSubject: Sven wacht op je. Bescherm je Vriendenreeks!\nList-Unsubscribe: <https://www.duolingo.com/unsubscribe>",
        body_snippet="""
START EEN LES
https://www.duolingo.com/course/it/nl-NL?email_type=practice_reminder

Het is tijd voor Italiaans
Zelfs een snelle Italiaanse les maakt een groot verschil!

Als je liever geen notificaties ontvangt, kun je je uitschrijven in
https://www.duolingo.com/unsubscribe?type=notify_practice&email=roberto@guagliardo.nl

(c)  Duolingo
5900 Penn Avenue
Pittsburgh PA 15206
USA
        """,
    )

    result = classify_email(example_email)
    print(f"Category: {result['category']}")
    print(f"Reason  : {result['reason']}")
