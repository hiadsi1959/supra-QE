# Travailler avec Supra-QE depuis un autre PC

Deux cas courants + **choix du disque** pour les sorties QE.

---

## A. Tout tourne sur le PC de calcul (recommandé)

Sur la machine qui a Quantum ESPRESSO :

```bash
cd /chemin/vers/supra-QE
./configurer.sh          # une fois (QE_BIN_DIR, venv, chemins)
./scripts/associer_binaires_qe.sh ~/q-e-qe-7.5/bin   # si besoin (pw.x, epw.x, fs.x…)
./DEMARRER.sh
```

Ouvre `http://127.0.0.1:8765/interface/` **sur cette machine**.

### Transfert du projet vers un nouveau PC

| Étape | Machine source | Machine cible |
|-------|----------------|---------------|
| 1 | `./EMBALLER.sh` (option `--include-outputs` si tu veux les `.out` / `.save`) | |
| 2 | Copier l’archive (rsync, scp, clé USB) | |
| 3 | | `tar xzf supra-QE_*.tar.gz && cd supra-QE` |
| 4 | | `./AUTO_TRANSFERT.sh -y --qe-bin /chemin/qe/bin` |
| 5 | | `./scripts/audit_profond.sh` |

Équivalents : `./configure.sh` (= `configurer.sh --install-prereqs`), `./INSTALL_AUTOMATIQUE.sh`.

**v1.4+** : la chaîne Tᶜ (WF1/WF2) est conçue pour un **PC de calcul musclé**. Spin / SOC multiplient le coût de `ph.x` et `epw.x`.

---

## B. Interface sur un PC, calculs sur un autre

La machine de calcul lance l’API ; le navigateur d’un autre PC du réseau s’y connecte.

### 1. Sur le PC de calcul (serveur)

Dans `config.env` :

```bash
export SUPRA_QE_HOST="0.0.0.0"   # écoute sur le réseau local
export SUPRA_ALLOW_LAN="1"       # obligatoire avec 0.0.0.0 (sinon repli 127.0.0.1)
export SUPRA_QE_PORT="8765"
export QE_BIN_DIR="/chemin/vers/qe/bin"
export SUPRA_API_TOKEN="choisis-un-secret"
# Si le navigateur distant est bloqué par CORS :
# export SUPRA_CORS_ORIGINS="http://192.168.1.42:8765,http://127.0.0.1:8765"
```

Puis :

```bash
./DEMARRER.sh
./STATUT.sh                    # vérifie /health
./scripts/audit_profond.sh --transfert
```

Note l’IP affichée, par ex. `http://192.168.1.42:8765/interface/`.

Pare-feu (exemple Ubuntu) :

```bash
sudo ufw allow 8765/tcp
```

### 2. Sur le PC distant (navigateur)

Avec un `SUPRA_API_TOKEN` (obligatoire en LAN), la page s’ouvre sans token mais
**tous les appels `/api/` renvoient 401**. Utilise le lien affiché par
`DEMARRER.sh` :

- `http://IP_DU_SERVEUR:8765/interface/?token=LE_SECRET`

L’interface mémorise le secret (`localStorage`) puis **le retire de la barre
d’adresse**, donc on ne le remet pas aux rechargements suivants.
Le paramètre `?api=http://IP:8765` n’est utile que si la page et l’API ne sont
pas sur la même origine (page ouverte depuis un autre serveur).

Sinon : bouton **📁 Chemins** → URL de l’API + token → **Appliquer & tester**.

Les dossiers `inputs/`, `outputs/`, `pseudos/` sont ceux **du serveur** (voir ci-dessous). Tu n’as pas besoin de copier QE sur le PC distant.

**Surface de Fermi 3D** : `fs.x` et **XCrySDen** tournent sur le **serveur**.
Si le serveur est sans écran (session SSH), XCrySDen n’a pas d’affichage :
l’API renvoie alors la commande et le chemin du `.bxsf` à ouvrir toi-même
(ou connecte-toi en `ssh -X`).

### 3. Sécurité

`0.0.0.0` + `SUPRA_ALLOW_LAN=1` exige aussi `SUPRA_API_TOKEN` (sinon l’API reste en `127.0.0.1`). Réserve au labo / réseau de confiance.

---

## C. Sorties sur ce disque ou sur un autre

Les gros fichiers QE (`.save/`, `.wfc*`) peuvent remplir le disque système.

**Depuis l’interface** (recommandé, y compris en cours de chaîne) :

1. Arrête `ph.x` / `pw.x` (⏹).
2. **📁 Chemins** → **Déplacer les sorties vers un autre disque**.
3. Choisis un montage (USB, `/mnt/…`) ou un chemin absolu.
4. L’API copie `outputs/`, remplace `supra-QE/outputs` par un **lien symbolique**, met à jour `config.env`. Les `.in` (`outdir = …/outputs/<mat>/`) et `_ph0/` restent valides.
5. **♻️ Reprendre** — ne relance pas à neuf.

Sans l’interface :

| Méthode | Quand l’utiliser |
|---------|------------------|
| `./configurer.sh` → question **Dossier outputs** | Machine neuve, dossier encore vide |
| `./configurer.sh --outputs-dir /mnt/ssd/outputs` | Script / non interactif |
| `export SUPRA_OUTPUTS_DIR=…` dans `config.env` | Permanent ; relancer `./DEMARRER.sh` |

L’API mappe toujours les chemins UI `outputs/Nb/classic/…` vers `SUPRA_OUTPUTS_DIR/Nb/classic/…`.

Dans **📁 Chemins** (navigateur) :

- Les champs **inputs / outputs** restent des **alias relatifs** (`outputs/Nb/classic`) pour l’interface.
- Le bandeau **serveur** affiche les chemins **absolus** et l’**espace disque libre** (via `/health`).

Exemple disque externe (CLI, dossier vide) :

```bash
sudo mkdir -p /mnt/ssd/supra-outputs && sudo chown "$USER" /mnt/ssd/supra-outputs
./configurer.sh --outputs-dir /mnt/ssd/supra-outputs -y --qe-bin ~/q-e/bin
```

---

## Vérifier l’API sur le PC de calcul

Sans navigateur :

```bash
curl -s http://127.0.0.1:8765/health | python3 -m json.tool
# Avec token (LAN) :
curl -s -H "X-Supra-Token: $SUPRA_API_TOKEN" \
  http://127.0.0.1:8765/api/diagnostics | python3 -m json.tool
```

`GET /health` : version, binaires QE, `inputs_dir` / `outputs_dir`, espace disque.  
`GET /api/diagnostics` : idem + liste des routes `/api/*` (audit post-transfert).

Audit automatique complet : `./scripts/audit_profond.sh`.

---

## Scripts d’interface nécessaires

| Fichier | Rôle |
|---------|------|
| `supra_config.js` | Flags UI (ex. SSCHA) |
| `supra_inputs.js` | Génération des `.in` QE / EPW |
| `supra_api_client.js` | Client HTTP (+ token `X-Supra-Token`) |
| `supra_plots.js` | Tracés SVG (Résultats) |
| `supra_timing.js` | Durées / ETA (horloge ph.x après reprise) |
| `supra_state.js` | État des étapes (done / running / interrupted…) |
| `supra_app.js` | Logique interface |
| `supra_i18n_dict.js` + `supra_i18n.js` | FR / EN |

Cette liste ne se maintient plus à la main : `AUTO_TRANSFERT.sh` et
`scripts/audit_profond.sh` la déduisent des balises `<script src>` de
`Interface_Supra_QE.html`. Pour la vérifier après transfert :

```bash
./scripts/audit_profond.sh          # inclut la présence de chaque .js
```

Côté serveur : `api/supra_api.py` + `api/supra_results.py`.

### Sans Internet (PC de calcul isolé)

Tous les scripts ci-dessus sont **locaux** : l’interface fonctionne hors ligne.
Seul **MathJax** (formules LaTeX de l’onglet *Aide*) vient d’un CDN
(`cdn.jsdelivr.net`). Sans Internet, les formules s’affichent en LaTeX brut —
aucune erreur JS, le reste de l’interface est intact.