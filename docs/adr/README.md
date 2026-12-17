# Decyzje architektoniczne

Zapisuj tu decyzje, które zmieniają architekturę projektu, np. granice modułów, kontrakty między systemami lub trwałe zależności infrastrukturalne. Dodaj link do nowego ADR-u w opisie PR. Przy review sprawdź potrzebę zapisania decyzji i jej uzasadnienie.

Zapisz każdy ADR jako osobny plik `NNNN-kebab-case.md` z kolejnym wolnym numerem od `0001`. Dostępne statusy to `Proposed`, `Accepted`, `Rejected`, `Deprecated` i `Superseded`. Bramka CI sprawdza nazwę, unikalność numeru, tytuł, status i sekcje.

```markdown
# 0001. Tytuł decyzji

Status: Proposed

## Context

Jaki problem rozwiązujemy i jakie ograniczenia mają znaczenie?

## Decision

Co wybieramy i dlaczego?

## Consequences

Jakie są skutki decyzji i jakie dalsze działania z niej wynikają?
```
