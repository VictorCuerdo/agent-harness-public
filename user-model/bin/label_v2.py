"""Turn labeller v2 for the external classifier: richer criteria, companion yes/no questions, a code-computed state field,
and the combination rules. Used by label_turns.py (--ext-variant) and labeller_ab.py (the experiment).

  question_set(variant)   variant "v1" (the original single choice), "hs" (v1 + hindsight), "v2" (English criteria + companions), "v2es" (Spanish)
  turn_state(b, variant)  v1: 3 fields; hs: adds the next assistant reply tail and the next user turn; v2: adds assistant_asked_question, computed here, not by the classifier
  combine(answers, asked_code) -> (label, p)   v2 rules; fixed a priori (not tuned on data); v1 = argmax and its probability
"""
import re

import label_turns as lt

ASKED_RE = re.compile(r"[?？][\s\"'”’)\]*_`>]*$")


def asked_question(tail):
    """True when the assistant's last message ends with a question mark (trailing quotes/markup ignored)."""
    return bool(ASKED_RE.search((tail or "").strip()))


HS_NOTE = ("The state may also carry assistant_next_reply_tail (how the assistant answered this user turn) and next_user_turn (what the "
           "user said next). They are hindsight: use them only as evidence of what user_turn meant, and classify user_turn itself.")


def turn_state(b, variant="v1"):
    s = lt.turn_state(b)
    if variant == "v1":
        return s
    if variant == "hs":  # hindsight: the successors, when they exist
        return {**s, **{k: b[f] for k, f in (("assistant_next_reply_tail", "next_assistant"), ("next_user_turn", "next_user")) if b.get(f)}}
    return {"first_turn_of_session": s["first_turn_of_session"], "assistant_asked_question": asked_question(b["assistant"]),
            "assistant_previous_message_tail": s["assistant_previous_message_tail"], "user_turn": s["user_turn"]}


def _o(what, not_for, ex):
    return {"what": what, "not_for": not_for, "examples": [ex]}


EN = {
    "instr": "The state is one USER turn from a coding-assistant session (any language) plus the tail of the assistant's previous "
             "message. assistant_asked_question is computed by code: true when that message ends with a question mark. Classify "
             "what the user's turn does. If it both corrects and starts new work, choose CORRECT. Choose APPROVE over ANSWER only "
             "when the user clearly lets the assistant proceed.",
    "labels": {
        "NEW_TASK": lt.LABEL_DEFS["NEW_TASK"], "APPROVE": lt.LABEL_DEFS["APPROVE"],
        "APPROVE_PARTIAL": lt.LABEL_DEFS["APPROVE_PARTIAL"], "STATUS_CHECK": lt.LABEL_DEFS["STATUS_CHECK"],
        "REJECT": _o("declines a proposal or result without giving any other direction",
                     "declining and saying what to do instead (STEER or CORRECT); accepting some items and declining others (APPROVE_PARTIAL)",
                     "no, don't do that"),
        "CORRECT": _o("says the assistant's previous output or behaviour was wrong, not what was wanted, or ignored something already said",
                      "adding a requirement without saying the old result was wrong (STEER); declining without saying it was wrong (REJECT); a question about progress (STATUS_CHECK)",
                      "no, that is not what I asked, I said the personal account"),
        "ANSWER": _o("gives the specific information or decision the assistant's previous message explicitly asked for",
                     "volunteering context nobody asked for (INFO); a bare go-ahead (APPROVE); a reply that also says the assistant was wrong (CORRECT)",
                     "assistant: which account should I use? user: the personal one, port 8443"),
        "STEER": _o("adds a requirement, constraint or change of priority or direction to the work in progress, without saying anything was wrong",
                    "a pure approval (APPROVE); context that asks for nothing (INFO); a complaint that the output was wrong (CORRECT); an unrelated new work item (NEW_TASK)",
                    "ok, but also make it work offline and keep the same API"),
        "INFO": _o("gives context, pasted material, results or an FYI that nobody asked for and that requests nothing new",
                   "replying to a question the assistant just asked (ANSWER); changing the work (STEER); saying something was wrong (CORRECT)",
                   "fyi the server was rebooted this morning, here is the log: ..."),
    },
    "asked": "The assistant's previous message ends by explicitly asking the user for information or a decision.",
    "wrong": "The user says the assistant's previous output or behaviour was wrong or not what they wanted.",
    "changes": "The user asks for something that changes the work in progress (a new requirement, constraint, priority or direction).",
}
ES = {
    "instr": "El estado es un turno de USUARIO de una sesión con un asistente de código (cualquier idioma) más el final del mensaje "
             "anterior del asistente. assistant_asked_question lo calcula el código: true cuando ese mensaje termina en signo de "
             "interrogación. Clasifica qué hace el turno del usuario. Si corrige y además empieza trabajo nuevo, elige CORRECT. "
             "Elige APPROVE en lugar de ANSWER solo cuando el usuario deja claramente que el asistente continúe.",
    "labels": {
        "NEW_TASK": "empieza un trabajo nuevo, sin relación con el hilo anterior (el primer turno de una sesión suele serlo)",
        "APPROVE": "acepta lo que el asistente propuso o hizo y le deja continuar (vale, sí, hazlo, opción B, adelante, gracias + seguir)",
        "APPROVE_PARTIAL": "acepta unas cosas y rechaza o cambia otras (por ejemplo '1 sí, 2 no', 'A pero no B')",
        "STATUS_CHECK": "pregunta cómo va, si ya está o pide una actualización",
        "REJECT": _o("rechaza una propuesta o un resultado sin dar otra dirección",
                     "rechazar y decir qué hacer en su lugar (STEER o CORRECT); aceptar unos puntos y rechazar otros (APPROVE_PARTIAL)",
                     "no, eso no lo hagas"),
        "CORRECT": _o("dice que lo anterior del asistente estaba mal, no era lo que quería, o que ignoró algo ya dicho",
                      "añadir un requisito sin decir que el resultado estaba mal (STEER); rechazar sin decir que estaba mal (REJECT); preguntar por el avance (STATUS_CHECK)",
                      "no, eso no es lo que pedí, dije la cuenta personal"),
        "ANSWER": _o("da el dato o la decisión concretos que el mensaje anterior del asistente pidió de forma explícita",
                     "aportar contexto que nadie pidió (INFO); un simple adelante (APPROVE); una respuesta que además dice que el asistente se equivocó (CORRECT)",
                     "asistente: ¿qué cuenta uso? usuario: la personal, puerto 8443"),
        "STEER": _o("añade un requisito, una restricción o un cambio de prioridad o de rumbo al trabajo en curso, sin decir que algo estaba mal",
                    "una aprobación pura (APPROVE); contexto que no pide nada (INFO); quejarse de que la salida estaba mal (CORRECT); un trabajo nuevo sin relación (NEW_TASK)",
                    "vale, pero que además funcione sin conexión y mantén la misma API"),
        "INFO": _o("aporta contexto, material pegado, resultados o un aviso que nadie pidió y que no solicita nada nuevo",
                   "responder a una pregunta que el asistente acaba de hacer (ANSWER); cambiar el trabajo (STEER); decir que algo estaba mal (CORRECT)",
                   "ojo, el servidor se reinició esta mañana, aquí está el log: ..."),
    },
    "asked": "El mensaje anterior del asistente termina pidiendo explícitamente al usuario información o una decisión.",
    "wrong": "El usuario dice que la salida o el comportamiento anterior del asistente estaba mal o no era lo que quería.",
    "changes": "El usuario pide algo que cambia el trabajo en curso (un requisito, restricción, prioridad o rumbo nuevos).",
}


def question_set(variant="v1", criteria=None):
    """v1 / hs: the original label question, with the active (or the given) criteria of label_loop.py's versioned question sets
    and, for hs, the hindsight note. With the original criteria, v1 is the unchanged lt.EXT_QUESTIONS (same cache keys)."""
    if variant in ("v1", "hs"):
        import label_loop as ll  # lazy: label_loop imports this module
        crit = criteria if criteria is not None else ll.active_criteria()
        if variant == "v1" and crit is None:
            return lt.EXT_QUESTIONS
        ins = lt.EXT_QUESTIONS["label"]["instructions"] + (" " + HS_NOTE if variant == "hs" else "")
        return {**lt.EXT_QUESTIONS, "label": {"type": "choice", "criteria": crit or lt.LABEL_DEFS, "instructions": ins}}
    t = {"v2": EN, "v2es": ES}[variant]
    return {**lt.EXT_QUESTIONS,
            "label": {"type": "choice", "criteria": t["labels"], "instructions": t["instr"]},
            "asked": {"type": "noul", "instructions": t["asked"]},
            "wrong": {"type": "noul", "instructions": t["wrong"]},
            "changes": {"type": "noul", "instructions": t["changes"]}}


def _runner_up(pr, drop):
    return max((k for k in pr if k != drop), key=pr.get)


def combine(ans, asked_code=False):
    """(label, p) from the answers of one request. v1 answers carry no companions -> argmax and its probability.
    Companion rules (noul p >= 0.5 = yes): ANSWER needs the assistant to have asked (code field or companion), INFO after an
    explicit ask is ANSWER; STEER without a work-changing request falls to the runner-up; CORRECT needs the user to say it was
    wrong (promoted from INFO/STEER/ANSWER at >= 0.7). A label changed by a companion carries the companion's certainty."""
    a = ans["label"]
    lab, p, pr = a["choice"], a["p"], a["probabilities"]
    asked, wrong, chg = (ans[k]["p"] if ans.get(k) else None for k in ("asked", "wrong", "changes"))
    if lab == "ANSWER" and asked is not None and asked < 0.5 and not asked_code:
        return "INFO", 1 - asked
    if lab == "INFO" and asked is not None and asked >= 0.5 and asked_code:
        return "ANSWER", asked
    if lab == "STEER" and chg is not None and chg < 0.5:
        return _runner_up(pr, "STEER"), 1 - chg
    if lab == "CORRECT" and wrong is not None and wrong < 0.5:
        return _runner_up(pr, "CORRECT"), 1 - wrong
    if lab in ("INFO", "STEER", "ANSWER") and wrong is not None and wrong >= 0.7:
        return "CORRECT", wrong
    return lab, p
