"""Synthetic bilingual facts. Each topic has the same two stable project bindings."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
  question: str
  east: str
  west: str
  general: str
  near: str
  compound: str


TOPICS = {
  "it": {
    "pl": Topic("O której zaczyna się kopia zapasowa?", "Kopia zapasowa zaczyna się o 02:00.",
                "Kopia zapasowa zaczyna się o 04:00.", "Kopia zapasowa zaczyna się o 03:00.",
                "Kopia zapasowa kończy się o 02:00.",
                "O której zaczyna się kopia zapasowa i kto ją nadzoruje?"),
    "en": Topic("When does the backup start?", "The backup starts at 02:00.",
                "The backup starts at 04:00.", "The backup starts at 03:00.",
                "The backup finishes at 02:00.", "When does the backup start and who supervises it?"),
  },
  "logistics": {
    "pl": Topic("Gdzie odbiera się przesyłki?", "Przesyłki odbiera się przy bramie północnej.",
                "Przesyłki odbiera się przy bramie południowej.", "Przesyłki odbiera się w recepcji.",
                "Przesyłki nadaje się przy bramie północnej.",
                "Gdzie odbiera się przesyłki i jaki dokument trzeba okazać?"),
    "en": Topic("Where are parcels collected?", "Parcels are collected at the north gate.",
                "Parcels are collected at the south gate.", "Parcels are collected at reception.",
                "Parcels are dispatched at the north gate.",
                "Where are parcels collected and which document must be shown?"),
  },
  "hr": {
    "pl": Topic("Kto zatwierdza wniosek urlopowy?", "Wniosek urlopowy zatwierdza lider zespołu.",
                "Wniosek urlopowy zatwierdza dyrektor.", "Wniosek urlopowy zatwierdza kierownik.",
                "Lider zespołu rejestruje wniosek urlopowy.",
                "Kto zatwierdza wniosek urlopowy i ile ma na to dni?"),
    "en": Topic("Who approves leave requests?", "The team lead approves leave requests.",
                "The director approves leave requests.", "The manager approves leave requests.",
                "The team lead logs leave requests.",
                "Who approves leave requests and how many days do they have to do so?"),
  },
}
