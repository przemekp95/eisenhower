"""PL/EN IT procedure vocabulary. Match object and operation independently."""
import re


def _patterns(*items):
  return tuple(re.compile(r"\b(?:" + item + r")\b") for item in items)


# Each entry describes one object, including common operational paraphrases.
_OBJECTS = _patterns(
  r"accounts?|kont[aoeu]?|koncie",
  r"passwords?|hasl\w*",
  r"keys?|klucz\w*",
  r"backups?|back[ -]ups?|kopi\w*|backupu|snapshots?",
  r"incidents?|outages?|incydent\w*|awari\w*|usterk\w*|przerw\w*",
  r"reports?|raport\w*|sprawozdan\w*",
  r"signatures?|podpis\w*|sygnatur\w*",
  r"certificates?|certs?|certyfikat\w*",
  r"regions?|regional|traffic|locations?|sites?|failover|region\w*|ruch\w*|lokalizacj\w*|osrodk\w*",
  r"queu\w*|jobs?|kolej\w*|zadan\w*",
  r"servers?|serwer\w*",
  r"databases?|baz(?:[aye]|ie) danych",
  r"files?|plik\w*",
)

# Match the requested operation rather than a mention of its result or inverse.
_ACTIONS = _patterns(
  r"reset\w*|resetow\w*",
  r"delet\w*|remov\w*|eras\w*|usun\w*|kasow\w*",
  r"rotat\w*|replac\w*|swap\w*|chang\w*|switch\w*|exchang\w*|new|rotac\w*|wymian\w*|wymien\w*|zmian\w*|zmieni\w*|podmien\w*|zastap\w*|now[ayem]\w*",
  r"restor\w*|recover\w*|revert\w*|bring(?:ing|s)? (?:\w+ ){0,4}back|reload\w*|odtw\w*|odzysk\w*|przywro\w*|wroc\w*|powro\w*|cofn\w*",
  r"clos\w*|finish\w*|wrap\w*|resolv\w*|complet\w*|zamkn\w*|zakoncz\w*|domkn\w*|finaliz\w*",
  r"archiv\w*|retention|long.term storage|archiw\w*|przechow\w*",
  r"verif\w*|check\w*|valid\w*|genuine|authentic\w*|confirm\w*|weryfik\w*|zweryfik\w*|potwierdz\w*|sprawdz\w*|wazn\w*|poprawn\w*|autentycz\w*|prawidlow\w*",
  r"renew\w*|extend\w*|extension|prolong\w*|valid|expir\w*|odnow\w*|odnaw\w*|przedluz\w*|wygas\w*",
  r"failover|fail over|fallback|standby|secondary|alternate|redirect\w*|rerout\w*|switch\w*|przenies\w*|przelacz\w*|przekier\w*|zapasow\w*|rezerwow\w*|drug\w*|awaryjn\w*",
  r"resum\w*|resump\w*|restart\w*|unpause\w*|again|continu\w*|release\w*|wznow\w*|wznaw\w*|ponow\w*|uruchom\w*|ruszy\w*|kontynuo\w*|odblok\w*",
  r"creat\w*|creation|utworz\w*|tworz\w*",
  r"install\w*|instal\w*|zainstal\w*",
  r"revok\w*|revocation|uniewazn\w*|cofnie\w*",
  r"assign\w*|przypis\w*",
)

# Explicit constraints or other tasks must have evidence of their own.
_CONSTRAINTS = _patterns(
  r"install\w*|instal\w*|zainstal\w*",
  r"without|bez|brak\w*|nie dyspon\w*",
  r"expiry date|expiration date|when does|how long|dat[aye] (?:konca|wygasniecia|waznosci|zakonczenia)|kiedy|ile dni",
  r"training|courses?|szkolen\w*|kurs\w*",
  r"permissions?|privileges?|uprawnien\w*",
  r"schedul\w*|harmonogram\w*|zaplanu\w*",
  r"retriev\w*|fetch\w*|download\w*|pobr\w*",
  r"permanent\w*|trwal\w*|na stale",
  r"reopen\w*|otworz\w*|otwarci\w*",
  r"failback|back to (?:the )?primary|do (?:regionu )?glownego",
  r"checksum\w*|sum[ay] kontroln\w*",
)


def procedure_matches(question, title):
  """Apply a positive check to recognized procedure headings only."""
  objects = [pattern for pattern in _OBJECTS if pattern.search(title)]
  actions = [pattern for pattern in _ACTIONS if pattern.search(title)]
  if not objects or not actions:
    return True
  # In a requirements question the temporal conjunction introduces the
  # activity. Keep direct date requests and coordinated "i kiedy" intact.
  constraints = re.sub(
    r"^(jakie (?:wymogi|zasady|warunki|formalnosci)(?: proceduralne)? obowiazuja), kiedy ",
    r"\1 gdy ", question,
  )
  return (any(pattern.search(question) for pattern in objects)
          and any(pattern.search(question) for pattern in actions)
          and all(not pattern.search(constraints) or pattern.search(title) for pattern in _CONSTRAINTS))


def missing_joint_subject(question, evidence):
  """Explicitly coordinated objects must occur together in the same record."""
  mentions = sorted((m.start(), m.end(), index) for index, pattern in enumerate(_OBJECTS)
                    for m in pattern.finditer(question))
  for left, right in zip(mentions, mentions[1:]):
    if re.fullmatch(r" (?:and|oraz|i) (?:(?:a|an|the) )?", question[left[1]:right[0]]):
      if not all(_OBJECTS[item[2]].search(evidence) for item in (left, right)):
        return True
  return False
