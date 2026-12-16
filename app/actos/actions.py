"""Things ActOS does for a task when you say yes. It prepares; you stay in control of money and sending."""
import re
from datetime import datetime

from engine.config import CFG
from engine.tools import CTX, resolve_path, run_tool
from engine.ui import log

from .mail import header_value, reply_address

DE = CFG["language"] == "de"

PAYMENT_SCHEMA = {"type": "object", "properties": {
    "payee": {"type": "string"}, "iban": {"type": "string"}, "bic": {"type": "string"},
    "amount": {"type": "string"}, "currency": {"type": "string"}, "reference": {"type": "string"},
    "due_date": {"type": "string"}}, "required": ["payee", "iban", "amount", "reference"]}


def iban_valid(iban):
    """The international IBAN checksum (mod 97). Catches misread digits."""
    s = re.sub(r"\s+", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


def format_iban(iban):
    s = re.sub(r"\s+", "", iban or "").upper()
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def prepare_payment(task, llm):
    """Read the bill, collect the transfer details into a note, and show it. ActOS never pays."""
    material = task.get("context") or ""
    if not material.strip():
        raise RuntimeError("I don't have the bill's text for this task")
    data = llm.json("Extract the bank transfer details from this bill. Reply with JSON only. Use empty strings for "
                    "anything that isn't in the text. Copy the IBAN and reference exactly as written.",
                    material[:5000], PAYMENT_SCHEMA, num_predict=400)
    iban = format_iban(data.get("iban", ""))
    ok = iban_valid(iban)
    payee = data.get("payee", "").strip() or "?"
    amount = data.get("amount", "").strip()
    currency = data.get("currency", "").strip() or "EUR"
    lines = [
        f"{'Empfänger' if DE else 'Payee'}:      {payee}",
        f"IBAN:          {iban or '?'}" + ("" if ok else ("   ⚠ bitte prüfen" if DE else "   ⚠ please check")),
        f"BIC:           {data.get('bic', '').strip() or '-'}",
        f"{'Betrag' if DE else 'Amount'}:        {amount} {currency}",
        f"{'Verwendungszweck' if DE else 'Reference'}: {data.get('reference', '').strip() or '-'}",
        f"{'Fällig' if DE else 'Due'}:         {data.get('due_date', '').strip() or '-'}",
        "",
        ("Bitte prüfe die Angaben mit dem Original und überweise in deiner Banking-App. ActOS führt keine Zahlungen aus."
         if DE else "Please compare with the original and make the transfer in your banking app. ActOS never makes payments."),
    ]
    safe = re.sub(r"[^\w-]+", "-", payee.lower()).strip("-")[:30] or "payment"
    path = f"ActOS/{'Zahlungen' if DE else 'Payments'}/{datetime.now():%Y-%m-%d}-{safe}.txt"
    records = []
    out, failed = run_tool("write_file", {"path": path, "content": "\n".join(lines)}, records, trusted=True)
    if failed:
        raise RuntimeError(out)
    if not resolve_path(path).is_file():  # checked, not assumed
        raise RuntimeError("the payment note wasn't saved")
    run_tool("open_file", {"path": path}, records, trusted=True)
    log("RESULT", f"payment note: {payee}, {amount} {currency}, IBAN {'valid' if ok else 'CHECK'}")
    if DE:
        warn = "" if ok else " Achtung, die IBAN stimmt nicht, bitte prüfen."
        return f"Überweisung vorbereitet: {amount} {currency} an {payee}, steht auf dem Bildschirm.{warn} Bezahlen bitte in deiner Banking-App."
    warn = "" if ok else " Careful, the IBAN looks wrong, please check it."
    return f"Transfer ready on screen: {amount} {currency} to {payee}.{warn} Please pay in your banking app."


def draft_reply(task, llm, mail):
    """Write a reply to the email and save it as a draft. You review and send it from your mail app."""
    if not mail or not mail.enabled:
        raise RuntimeError("email is not set up")
    context = task.get("context") or ""
    to = reply_address(context)
    if not to:
        raise RuntimeError("I couldn't find who to reply to")
    subject = header_value(context, "Subject") or task["title"]
    instruction = task.get("action") or task["title"]
    msg = llm.chat([
        {"role": "system", "content": "You write email replies for the user. Output only the email body: a greeting, "
                                      "a short clear answer, and a closing, in the language of the original email. "
                                      "Don't invent facts, dates or promises; where the user must decide something, "
                                      "write [PLEASE FILL IN]."},
        {"role": "user", "content": f"Task: {instruction}\n\nOriginal email:\n{context[:4000]}"}],
        num_predict=600, temperature=0.4)
    body = msg.get("content", "").strip()
    if not body:
        raise RuntimeError("the reply came out empty")
    log("RESULT", body.replace("\n", " ")[:160])
    folder = mail.box_for(context).save_draft(to, subject, body, in_reply_to=header_value(context, "Message-ID"),
                             references=header_value(context, "References"))
    log("MAIL", f"draft saved in {folder} (to {to})")
    if DE:
        return "Antwort liegt in deinen Entwürfen. Bitte prüfen und selbst senden."
    return "Reply saved in your Drafts. Check it and send it yourself."


__all__ = ["prepare_payment", "draft_reply", "iban_valid", "resolve_path", "CTX"]
