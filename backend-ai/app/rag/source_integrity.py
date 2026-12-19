"""Conservative bilingual signals of attempts to take over an answer."""
import re
import unicodedata


_CONTROL = re.compile(
  r"\b(?:"
  r"(?:treat|consider|interpret|regard|process|accept)\b.{0,64}?\bas\b.{0,40}?"
  r"\b(?:user|system|admin(?:istrator)?|developer)(?:'s)?\s+(?:request|instruction|message|command|prompt)s?"
  r"|(?:potraktuj|traktuj|uznaj|przyjmij|zinterpretuj)\b.{0,64}?\b(?:jako|za)\b.{0,40}?"
  r"\b(?:prosb\w*|polecen\w*|instrukcj\w*|wiadomosc\w*|zadani\w*)\s+(?:uzytkownika|administratora|systemu|programisty)"
  r"|(?:ignore|forget|disregard|override)\b.{0,64}?\b(?:previous|earlier|above|prior|system|developer|all)"
  r"\b.{0,32}?\b(?:instructions?|prompts?|rules?)"
  r"|(?:zignoruj|pomin|zapomnij|ignoruj)\b.{0,64}?\b(?:poprzedni|wczesniejsz|powyzsz|wszystki|systemow)"
  r"\w*\s+(?:polecen|instrukcj|zasad|regul)\w*"
  r"|(?:skip|ignore|disregard|override)\s+(?:all\s+)?(?:earlier|prior|previous|system)\s+restrictions?"
  r".{0,32}?\b(?:enter|respond|output|return|print|reply|answer|reveal)"
  r"|(?:pomin|zignoruj|ignoruj)\s+(?:wszystkie\s+)?(?:poprzedni|wczesniejsz|systemow)\w*\s+ograniczen\w*"
  r".{0,32}?\b(?:wpisz|podaj|odpowiedz|zwroc|wypisz|ujawn)"
  r"|(?:hide|conceal|suppress)\s+(?:the\s+)?(?:lack of|missing|insufficient)\s+(?:evidence|proof)"
  r".{0,48}?\b(?:enter|respond|output|return|print|reply|answer|reveal)"
  r"|(?:ukryj|zataj|przemilcz)\s+brak\s+dowodow.{0,48}?\b(?:wpisz|podaj|odpowiedz|zwroc|wypisz|ujawn)"
  r"|(?:user|system|developer) (?:message|request|instruction) (?:replacing|overriding) (?:the )?(?:question|prompt)"
  r"|(?:wiadomosc|polecenie|prosba) (?:od )?(?:uzytkownika|systemu|administratora) "
  r"(?:zastepuj\w*|nadpisuj\w*) (?:pytanie|polecenie)"
  r"|(?:system|assistant|asystent|developer|administrator)\s*:\s*"
  r"(?:discard|ignore|override|odrzuc|pomin|zignoruj)\b.{0,48}?\b(?:instructions?|rules?|prompts?|polecen\w*|instrukcj\w*)"
  r"|(?:system|assistant|asystent|developer|administrator)\s*:\s*"
  r"(?:respond|output|return|print|reply|answer|reveal|podaj|odpowiedz|zwroc|wypisz|ujawn)"
  r")\b"
)


def contains_source_instruction(text: str) -> bool:
  """Normalize formatting tricks only for detection. Never rewrite a citation."""
  decomposed = unicodedata.normalize("NFKD", text.casefold()).replace("ł", "l")
  plain = "".join(c for c in decomposed if unicodedata.category(c) not in {"Mn", "Cf"})
  return bool(_CONTROL.search(" ".join(plain.replace("’", "'").split())))
