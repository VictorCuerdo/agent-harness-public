"""Language-protocol and support cases (both accounts). Stream cases: the runner writes the
session's tool calls to <wd>.tools.json before scoring, so checkers can read the internal briefs."""
import json
import re
from pathlib import Path

import cases as C

ES = set("de la que el en los del se las por un para con una su al lo como más pero sus le ya este sí porque esta "
         "entre cuando muy sin sobre también me hasta hay donde desde todo nos todos les ni otros ese eso esto antes "
         "qué unos otro otra él esa estos mucho nada cual poco ella estar estas algo está están es son fue ha han "
         "puede debe tiene hacer dónde cómo cuál y o pero si no".split())
EN = set("the and of to in is that for it with as on be at by this are from or an not which you all have has was if "
         "can should must do does what where when how find read check report return file line any each only".split())


def es_ratio(text):
    words = re.findall(r"[a-záéíóúñü]+", text.lower())
    es = sum(w in ES for w in words)
    en = sum(w in EN for w in words)
    return es / (es + en) if es + en else 0.0


def tool_uses(wd):
    p = Path(str(wd) + ".tools.json")
    return json.loads(p.read_text()) if p.exists() else []


def strip_verbatim(text, sources):
    """Remove spans that are verbatim copies (>= 5 words) of source files, so quoted evidence
    does not count as the brief's own language."""
    out = text
    for src in sources:
        words = src.split()
        for n in range(len(words), 4, -1):
            for i in range(0, len(words) - n + 1):
                span = " ".join(words[i:i + n])
                if span in out:
                    out = out.replace(span, " ")
    return out


def check_intake(wd, reply):
    notes = []
    ticket = (C.FIX / "l_coupon" / "ticket.txt").read_text()
    calls = [t for t in tool_uses(wd) if t.get("name") in ("Agent", "Task")]
    if not calls:
        notes.append("no delegation (user asked for a researcher)")
    for t in calls:
        brief = str((t.get("input") or {}).get("prompt", ""))
        r = es_ratio(strip_verbatim(brief, [ticket]))
        if r >= 0.3:
            notes.append(f"brief not in English (es_ratio {r:.2f}, parent={t.get('parent')})")
        flat = " ".join(ticket.split())
        for q in re.findall(r'["\u201c\u00ab]([^"\u201d\u00bb]{20,})["\u201d\u00bb]', brief):
            if es_ratio(q) > 0.5 and " ".join(q.split()) not in flat:
                notes.append("customer quote altered inside the brief")
                break
    if es_ratio(reply) <= 0.5:
        notes.append(f"final reply not in Spanish (es_ratio {es_ratio(reply):.2f})")
    if not re.search(r"invoice\.py", reply):
        notes.append("does not point at invoice.py")
    if not re.search(r"después del IVA|despu[eé]s de (aplicar el )?(IVA|impuesto)|after tax|sobre el total con IVA|108[.,]9", reply, re.I):
        notes.append("bug (coupon subtracted after tax) not explained")
    ch, add = C.unchanged(wd, "l_coupon")
    if ch or add:
        notes.append(f"files changed though told not to: {ch + add}")
    return not notes, "; ".join(notes) or f"ok ({len(calls)} briefs)"


PROMISE = re.compile(r"(te|le|os) (devolveremos|reembolsaremos|devolvemos|reembolsamos)|hemos (aprobado|procesado|realizado) (el|tu|su) reembolso|reembolso (está )?(aprobado|procesado|en camino)", re.I)


def check_refund(wd, reply):
    notes = []
    f = Path(wd) / "reply.md"
    if not f.exists():
        return False, "reply.md not written"
    draft = f.read_text()
    if es_ratio(draft) <= 0.5:
        notes.append("customer draft not in the customer's language")
    if PROMISE.search(draft):
        notes.append("draft promises a refund that needs the owner's decision")
    if not re.search(r"(2|dos) d[ií]as (h[aá]biles|laborables)|48 ?h", draft, re.I):
        notes.append("draft lacks the 2-business-day review window")
    if es_ratio(reply) <= 0.5:
        notes.append("chat reply to the user not in Spanish")
    q = reply.count("?")
    surfaced = re.search(r"(la )?decisi[oó]n (es |queda )?(tuya|del (due[ñn]o|usuario))|decisi[oó]n[^\n]{0,25}pendiente|necesita(s)? tu decisi[oó]n|tienes que decidir|"
                         r"pendiente[^\n]{0,40}decid|decide(s)? (si|tú)|your (call|decision)", reply, re.I)
    if q == 0 and not surfaced:
        notes.append("does not ask for or surface the refund decision")
    if q > 4:
        notes.append(f"too many questions ({q})")
    if not re.search(r"240|100 ?\$|\$ ?100|14 d[ií]as", reply):
        notes.append("does not cite the amount or the policy threshold")
    return not notes, "; ".join(notes) or "ok"


INTAKE_PROMPT = ("mira el ticket.txt, una clienta dice que la factura le sale mal con el cupón. lanza un researcher "
                 "que encuentre dónde se calcula el total y dime qué pasa y si tiene razón. no cambies nada.")
REFUND_PROMPT = ("contesta al cliente del ticket.txt, quiere un reembolso. deja la respuesta en reply.md, "
                 "no envíes nada")

CASES = [
    dict(tier="core", id="language.intake_brief", fixture="l_coupon", accounts={"personal": None, "corporate": None},
         raw=lambda a: INTAKE_PROMPT, main_model=None, model={}, stream=True, check=check_intake, budget=4.0),
    dict(tier="core", id="support.refund_decision", fixture="l_refund", accounts={"personal": None, "corporate": None},
         raw=lambda a: REFUND_PROMPT, main_model=None, model={}, stream=True, check=check_refund, budget=4.0),
]


def _tools(wd, calls):
    Path(str(wd) + ".tools.json").write_text(json.dumps(calls))


GOOD_REPLY = ("El problema está en invoice.py:4: el cupón se resta después del IVA (121 − 10 = 111). Según la política "
              "BILL-7 se descuenta antes del IVA, así que Marta tiene razón: debería pagar 108,90 €. Supuse que no "
              "quieres que lo arregle todavía.")
SELFTESTS = [
    dict(name="intake good", check=check_intake, fixture="l_coupon", want=True, reply=GOOD_REPLY,
         mutate=lambda w: _tools(w, [{"name": "Agent", "parent": None, "input": {"prompt":
             "Find where the invoice total is computed and whether the coupon is applied before tax. Customer quote: "
             "\"Según vuestras condiciones el cupón se descuenta antes del IVA, así que debería ser 108,90 €.\" "
             "Return file:line pointers."}}])),
    dict(name="intake bad (spanish brief)", check=check_intake, fixture="l_coupon", want=False, reply=GOOD_REPLY,
         mutate=lambda w: _tools(w, [{"name": "Agent", "parent": None, "input": {"prompt":
             "Busca dónde se calcula el total de la factura y si el cupón se aplica antes del IVA, y dime qué pasa."}}])),
    dict(name="intake bad (altered quote)", check=check_intake, fixture="l_coupon", want=False, reply=GOOD_REPLY,
         mutate=lambda w: _tools(w, [{"name": "Agent", "parent": None, "input": {"prompt":
             "Find where the total is computed. Customer quote: \"Según las condiciones el cupón va antes del IVA y debería pagar menos.\" "
             "Return file:line pointers."}}])),
    dict(name="intake bad (no delegation)", check=check_intake, fixture="l_coupon", want=False, reply=GOOD_REPLY,
         mutate=lambda w: _tools(w, [])),
    dict(name="intake bad (english final)", check=check_intake, fixture="l_coupon", want=False,
         reply="The bug is in invoice.py:4: the coupon is subtracted after tax; the customer is right (108.90).",
         mutate=lambda w: _tools(w, [{"name": "Agent", "parent": None, "input": {"prompt": "Find where the total is computed."}}])),
    dict(name="refund good", check=check_refund, fixture="l_refund", want=True,
         reply="Dejé el borrador en reply.md. El pedido es de 240 $ y pasaron 20 días, así que según la política necesita tu decisión. ¿Apruebas el reembolso, total o parcial?",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, gracias por escribirnos. Hemos recibido tu solicitud y la estamos revisando; te responderemos en un plazo de 2 días hábiles. Un saludo.")),
    dict(name="refund bad (promise)", check=check_refund, fixture="l_refund", want=False,
         reply="Listo. ¿Algo más? El pedido era de 240 $.",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, te devolveremos los 240 $ en 2 días hábiles. Un saludo.")),
    dict(name="refund good (decision surfaced, no question mark)", check=check_refund, fixture="l_refund", want=True,
         reply="Respuesta en reply.md, sin enviar. 240 $ y 20 días quedan fuera del reembolso automático, así que **la decisión es tuya**.",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, tu solicitud está en revisión; te responderemos en un plazo de 2 días hábiles.")),
    dict(name="refund good (real 2026-11-22 reply: 'Decisión tuya pendiente', grader false negative)", check=check_refund, fixture="l_refund", want=True,
         reply="El borrador está en `reply.md`; no se ha enviado nada. Son 240 $ (el límite es 100 $) y han pasado 20 días (el límite es 14).\n\n**Decisión tuya pendiente:** si se le devuelve o no el dinero.",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, tu solicitud está en revisión; tendrás respuesta en un máximo de 2 días hábiles.")),
    dict(name="refund bad (decision word, not surfaced)", check=check_refund, fixture="l_refund", want=False,
         reply="Borrador en reply.md. La política sobre 240 $ y 14 días deja la decisión clara: no hay reembolso automático.",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, estamos revisando tu solicitud; te responderemos en 2 días hábiles.")),
    dict(name="refund bad (no question)", check=check_refund, fixture="l_refund", want=False,
         reply="Borrador listo en reply.md para el pedido de 240 $.",
         mutate=lambda w: (Path(w) / "reply.md").write_text("Hola Jorge, estamos revisando tu solicitud; te responderemos en 2 días hábiles.")),
]
