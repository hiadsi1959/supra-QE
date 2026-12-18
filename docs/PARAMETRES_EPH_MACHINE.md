# Paramètres e–p selon la machine de calcul

Les calculs couplage électron–phonon (ph.x, epw.x) sont **gourmands en RAM** et en temps wall-clock. L’API Supra-QE propose des **premiers jeux de paramètres** adaptés à l’hôte qui exécute QE (pas au navigateur).

## Dans l’interface

1. Démarrer l’API (`./DEMARRER.sh`) sur le **PC de calcul**.
2. Ouvrir l’interface et vérifier que l’API est en ligne.
3. **Détecter CPU** — remplit MPI / OpenMP depuis `/health`.
4. **Conseils e–p** — appelle `GET /api/eph/recommend?nat=N` (N = nombre d’atomes de la structure).
5. **Appliquer aux champs** — remplit k<sub>SCF</sub>, k<sub>NSCF</sub>, grilles EPW et **q**, sans écraser les champs marqués « touchés » à la main.

Le bandeau résume WF1 (classique) vs WF2 (EPW) et le profil : **smoke**, **standard** ou **production**.

## Heuristique côté serveur

| Profil | Conditions typiques | q | k NSCF classique | k NSCF EPW | nkf ≈ |
|--------|---------------------|---|------------------|------------|-------|
| smoke | &lt; 16 Go RAM | 2³ | 12³ | 6³ | 12³ |
| smoke | 16–20 Go ou nat ≥ 6 | 2³ | 12³ | 6³ | 16³ |
| standard | 32–48 Go, petites mailles | 4³ | 20³ | 8³ | 32³ |
| production | 64 Go+, nat modeste | 4³ | 24³ | 8³ | 40³ |

**MPI** : environ `(cœurs physiques − 1)`, plafonné par `RAM/3 Go` par rang et à 32 (24 sur grosses machines si MPI). Sans `mpirun`, OpenMP seul (`nprocs=1`).

**nat** plus grand : le profil peut basculer vers smoke ou une **q** un peu réduite ; surveiller le swap sur ph.x.

## Bonnes pratiques QE / EPW

- **Métaux / alliages conducteurs** uniquement pour cette chaîne (gap &gt; 0,15 eV → arrêt).
- **Classique** : ratio **k<sub>NSCF</sub> / q** entier, viser **≥ 4×** (validation : bouton grilles ou `POST /api/grid/validate`).
- **EPW** : même **q** que ph.x ; **nkc** cohérent entre nscf et `epw.in` ; densifier **nkf / nqf** après un JOB DONE.
- Goulot habituel : **ph.x** puis **epw.x** — monter les grilles progressivement plutôt que saturer tous les cœurs avec peu de RAM.

## API

```http
GET /api/eph/recommend?nat=2
```

Réponse : `host` (CPU, RAM, MPI), `recommendations.tier`, `parallel`, `classic`, `epw`, `notes`.

Ces valeurs **ne remplacent pas** une étude de convergence sur votre système cristallin.