import os
import imaplib
from dotenv import load_dotenv
from email import message_from_bytes
from email.header import decode_header, make_header
from llm_classifier import EmailForClassification, classify_email


def load_imap_config():
    """
    Lees IMAP-configuratie uit .env en valideer de belangrijkste velden.
    """
    load_dotenv()

    host = os.getenv("IMAP_HOST")
    port = os.getenv("IMAP_PORT")
    user = os.getenv("IMAP_USER")
    password = os.getenv("IMAP_PASSWORD")
    use_ssl = os.getenv("IMAP_USE_SSL", "true").lower() in ("1", "true", "yes", "y")

    missing = [name for name, value in [
        ("IMAP_HOST", host),
        ("IMAP_PORT", port),
        ("IMAP_USER", user),
        ("IMAP_PASSWORD", password),
    ] if not value]

    if missing:
        raise RuntimeError(
            f"Ontbrekende IMAP-config in .env: {', '.join(missing)}"
        )

    try:
        port = int(port)
    except ValueError:
        raise RuntimeError("IMAP_PORT moet een geheel getal zijn")

    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "use_ssl": use_ssl,
    }


def connect_imap(config):
    """
    Maakt verbinding met de IMAP-server en logt in.
    Retourneert een ingelogde client.
    """
    if config["use_ssl"]:
        client = imaplib.IMAP4_SSL(config["host"], config["port"])
    else:
        client = imaplib.IMAP4(config["host"], config["port"])

    client.login(config["user"], config["password"])
    return client


def count_inbox_messages(config):
    """
    Tel het aantal berichten in INBOX.
    """
    client = connect_imap(config)
    status, data = client.select("INBOX")
    if status != "OK":
        client.logout()
        raise RuntimeError(f"Kan INBOX niet selecteren: status={status}, data={data}")

    try:
        total_messages = int(data[0])
    except (ValueError, TypeError):
        client.logout()
        raise RuntimeError(f"Kon aantal berichten niet parsen uit: {data}")

    client.logout()
    return total_messages


def load_folder_mapping():
    """
    Lees mapnamen uit .env op basis van categorieën.
    Voorbeeld in .env:
      SPAM=Spam
      SCAM=Spam
      SHIPPING=Verzending
      IMPORTANT=Belangrijk

    Als een categorie niet in .env staat, wordt de mapnaam gelijk aan de categorie.
    """
    # Dit moet aansluiten op de categorieën in category_config
    from category_config import get_category_definitions  # lazy import

    mapping = {}
    for category in get_category_definitions():
        env_value = os.getenv(category.tag)
        if env_value:
            mapping[category.tag] = env_value
        elif category.folder:
            mapping[category.tag] = category.folder
        else:
            mapping[category.tag] = category.tag  # default: zelfde naam als categorie

    return mapping


def ensure_mailbox(client, mailbox_name):
    """
    Zorg dat de mailbox bestaat. Als 'create' faalt omdat hij al bestaat, negeren we dat.
    """
    # IMAP mailbox namen zijn vaak UTF-7; voor simpele namen (ASCII) is dit oké.
    status, _ = client.list(pattern=f'"{mailbox_name}"')
    if status == "OK":
        # Als er iets terugkomt, bestaat hij al. Sommige servers geven echter altijd OK met lege data.
        # Daarom: als er niets is, proberen we alsnog te maken.
        pass

    resp, data = client.create(mailbox_name)
    if resp == "OK":
        return  # succesvol aangemaakt
    # Veel servers geven "ALREADYEXISTS" of vergelijkbaar terug; dat is geen harde fout.
    # We laten het verder zo.


def decode_header_value(value):
    if not value:
        return ""
    try:
        decoded = str(make_header(decode_header(value)))
    except Exception:
        decoded = value
    return decoded


def extract_body_snippet(msg, max_chars=5000):
    """
    Haal een tekstfragment uit de email body (geprefereerd text/plain).
    """
    body = ""

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in disp:
                try:
                    payload = part.get_payload(decode=True) or b""
                    charset = part.get_content_charset() or "utf-8"
                    body = payload.decode(charset, errors="replace")
                    break
                except Exception:
                    continue
    else:
        try:
            payload = msg.get_payload(decode=True) or b""
            charset = msg.get_content_charset() or "utf-8"
            body = payload.decode(charset, errors="replace")
        except Exception:
            body = ""

    return body[:max_chars]


def message_to_email_for_classification(msg) -> EmailForClassification:
    """
    Zet een email.message.EmailMessage om naar EmailForClassification
    """
    from_header = decode_header_value(msg.get("From", ""))
    subject = decode_header_value(msg.get("Subject", ""))

    # From name / email grofweg splitsen; later kun je dit verfijnen met email.utils.parseaddr
    from email.utils import parseaddr
    name, addr = parseaddr(from_header)

    headers_raw = ""
    try:
        # 'as_string' kan groot zijn, maar we gebruiken alleen headers/1e stuk
        headers_raw = msg.as_string().split("\n\n", 1)[0][:2000]
    except Exception:
        headers_raw = ""

    body_snippet = extract_body_snippet(msg, max_chars=5000)

    return EmailForClassification(
        from_name=name or from_header,
        from_email=addr or None,
        subject=subject,
        headers_raw=headers_raw,
        body_snippet=body_snippet,
    )


def move_message(client, msg_id: bytes, target_mailbox: str):
    """
    Verplaats een bericht (UID/sequence ID) naar een andere mailbox:
    - copy naar target
    - markeer als \Deleted in huidige mailbox
    - expunge
    """
    # msg_id is hier een sequence-nummer (bv. b'123')
    resp, _ = client.copy(msg_id, target_mailbox)
    if resp != "OK":
        print(f"Kon bericht {msg_id} niet kopiëren naar {target_mailbox}")
        return

    client.store(msg_id, "+FLAGS", "\\Deleted")


def clean_emails(config, limit: int | None = None):
    """
    Loop door INBOX, classificeer elke mail en verplaats naar map op basis van categorie.
    Verwerkt nu de NIEUWSTE mails eerst.
    """
    folder_mapping = load_folder_mapping()
    client = connect_imap(config)

    try:
        status, _ = client.select("INBOX")
        if status != "OK":
            raise RuntimeError("Kan INBOX niet selecteren")

        status, data = client.search(None, "ALL")
        if status != "OK" or not data or not data[0]:
            print("Geen berichten gevonden in INBOX.")
            return

        msg_ids = data[0].split()          # standaard: oud -> nieuw
        msg_ids = msg_ids[::-1]            # draai om: nieuw -> oud

        if limit is not None:
            msg_ids = msg_ids[:limit]

        print(f"Ga {len(msg_ids)} berichten verwerken (beginnend bij de nieuwste)...")

        for idx, msg_id in enumerate(msg_ids, start=1):
            typ, msg_data = client.fetch(msg_id, "(RFC822)")
            if typ != "OK":
                print(f"[{idx}] Kon bericht {msg_id} niet ophalen.")
                continue

            raw_email = msg_data[0][1]
            msg = message_from_bytes(raw_email)

            email_for_llm = message_to_email_for_classification(msg)
            result = classify_email(email_for_llm)
            category = result["category"]

            mapped_category = "SPAM" if category == "SCAM" else category
            target_mailbox = folder_mapping.get(mapped_category, mapped_category)

            ensure_mailbox(client, target_mailbox)
            move_message(client, msg_id, target_mailbox)

            print(f"[{idx}/{len(msg_ids)}] {email_for_llm.subject!r} -> {category} -> {target_mailbox}")

        client.expunge()

    finally:
        client.logout()



def triage_emails(config, limit: int = 20):
    """
    Alleen classificeren en tonen (niet verplaatsen).
    Verwerkt de NIEUWSTE mails eerst.
    """
    client = connect_imap(config)

    try:
        status, _ = client.select("INBOX")
        if status != "OK":
            raise RuntimeError("Kan INBOX niet selecteren")

        status, data = client.search(None, "ALL")
        if status != "OK" or not data or not data[0]:
            print("Geen berichten gevonden in INBOX.")
            return

        msg_ids = data[0].split()
        msg_ids = msg_ids[::-1]        # nieuw -> oud
        msg_ids = msg_ids[:limit]

        print(f"Triage van de eerste {len(msg_ids)} NIEUWSTE berichten uit INBOX:\n")

        for idx, msg_id in enumerate(msg_ids, start=1):
            typ, msg_data = client.fetch(msg_id, "(RFC822)")
            if typ != "OK":
                print(f"[{idx}] Kon bericht {msg_id} niet ophalen.")
                continue

            raw_email = msg_data[0][1]
            msg = message_from_bytes(raw_email)
            
            email_for_llm = message_to_email_for_classification(msg)
        
            result = classify_email(email_for_llm)

            print(f"[{idx}] From: {email_for_llm.from_name} <{email_for_llm.from_email}>")
            print(f"     Subject : {email_for_llm.subject}")
            print(f"     Category: {result['category']}")
            print(f"     Reason  : {result['reason']}")
            print()

    finally:
        client.logout()


def run_menu(config):
    while True:
        total = count_inbox_messages(config)
        print()
        print(f"IMAP-server : {config['host']}:{config['port']}")
        print(f"Gebruiker   : {config['user']}")
        print(f"INBOX       : {total} berichten")
        print()
        print("Kies een optie:")
        print("  1) Clean emails (classify + verplaatsen)")
        print("  2) Triage emails (classify + alleen tonen)")
        print("  q) Afsluiten")
        choice = input("Keuze: ").strip().lower()

        if choice == "1":
            # Pas 'limit' aan als je eerst voorzichtig wilt testen (bijv. 50)
            clean_emails(config, limit=None)
        elif choice == "2":
            triage_emails(config, limit=20)
        elif choice == "q":
            break
        else:
            print("Ongeldige keuze, probeer opnieuw.")


def main():
    try:
        config = load_imap_config()
        run_menu(config)
    except Exception as e:
        print(f"Fout: {e}")


if __name__ == "__main__":
    main()
