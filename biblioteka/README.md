# Biblioteka prawa LawHub

Polskie prawo jako repozytorium: każdy akt to folder, każdy artykuł to osobny plik.
Historia pliku to historia artykułu, a zmiana prawa to pull request, w którym widać
dokładnie, które przepisy się zmieniają.

> Teksty pochodzą z projektu nalegalu (CC0) i nie są tekstem urzędowym.
> Obowiązuje wyłącznie tekst ogłoszony w Dzienniku Ustaw.

## Księgi

- [Ruch drogowy](ksiegi/ruch-drogowy/) — 18 aktów

W Polsce nie ma jednego „kodeksu drogowego”: przepisy o ruchu drogowym są rozproszone
w kilkunastu ustawach i rozporządzeniach. **Księga** zbiera je w jeden spis treści,
podzielony na części, tak jak wydawnicze zbiory przepisów. Każdy akt leży w bibliotece
raz (w folderze `akty/`), a księgi tylko się do niego odwołują, czasem do wybranych
rozdziałów (np. z Kodeksu wykroczeń tylko rozdział o wykroczeniach w komunikacji).
Dzięki temu zmiana jednego artykułu jest jedną zmianą, nawet jeśli artykuł należy do
kilku ksiąg.

## Jak czytać

- `ksiegi/<księga>/` – spis treści księgi z linkami do aktów i rozdziałów.
- `akty/<akt>/README.md` – metryczka aktu i jego zawartość.
- `akty/<akt>/<dział>/<rozdział>/art-0081.md` – artykuł 81. W rozporządzeniach
  jednostki „§” mają pliki `par-0001.md`.
- `akty/<akt>/akt.yaml` – dane aktu: ELI, tytuł, stan prawny, źródło tekstu.
- `akty/<akt>/tematy.yaml` – tematy przypisane przepisom.
- `tematy.yaml` – drzewo tematów wspólne dla całej biblioteki.

Biblioteka ma 18 aktów.

## Tematy

Temat to etykieta przepisu, np. `transport.vehicles.inspection` (badania techniczne).
Tematy tworzą drzewo: obserwowanie `transport.vehicles` obejmuje wszystkie tematy pod nim.
Temat przypisany artykułowi obejmuje też jego ustępy i punkty, a temat przypisany
rozdziałowi obejmuje wszystkie artykuły rozdziału.

W aplikacji LawHub użytkownik obserwuje tematy (sam albo z ankiety czy przez swoje AI).
Gdy pull request zmienia przepis z obserwowanym tematem, dostaje powiadomienie.

## Jak zmienia się prawo w bibliotece

- Gałąź `main` to prawo obowiązujące dziś.
- **Projekt ustawy** wniesiony do Sejmu to otwarty pull request z proponowanym brzmieniem,
  aktualizowany po kolejnych czytaniach i zamykany, jeśli projekt przepadnie.
- **Ustawa ogłoszona w Dzienniku Ustaw** to pull request z datą wejścia w życie,
  scalany w dniu, w którym zmiana zaczyna obowiązywać.
- Zmiany już uchwalone, które jeszcze nie weszły w życie, są w każdym akcie w sekcji
  „Zmiany oczekujące na wejście w życie”.

O nowych aktach i zmianach dowiadujemy się z Dziennika Ustaw (przez API ELI Sejmu),
a o projektach ustaw z API Sejmu (druki i przebieg procesu legislacyjnego).

## Jak powstaje

Wszystko w `akty/` jest generowane poleceniem `python manage.py build_library` w
repozytorium LawHub. Ręcznie edytuje się `katalog.yaml` (lista aktów) i definicje ksiąg
(`ksiegi/*/ksiega.yaml`).
