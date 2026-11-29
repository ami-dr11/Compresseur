# Plateforme de compression de fichiers

Moteur de compression multi-codecs pour l'application Streamlit. Le front
(`app.py`) n'a pas été modifié : il continue d'appeler `available_codecs()`,
`compress_file()` et `decompress_file()` via `compression_core.py`.

## Principe

- **Texte et fichiers non média** : compression sans perte obligatoire. La
  restauration est vérifiée octet pour octet avec SHA-256.
- **Images, audio et vidéo** : des codecs spécialisés avec perte sont essayés,
  mais un candidat n'est retenu que s'il respecte les seuils de qualité. Sinon,
  le moteur se replie sur le sans perte.
- **Sélection** : le plus petit candidat conforme est choisi. Les autres
  candidats restent visibles avec le CLI.
- **Conteneur `.bin` v2** : il stocke les métadonnées et le payload. Pour le
  sans perte, la restauration décompresse et vérifie le SHA-256. Pour l'avec
  perte, elle extrait le média compressé natif (`.avif`, `.opus`, `.webm`,
  etc.), et non les octets d'origine.

Le conteneur v1 (ancien format sans perte) reste lisible.

## Codecs pris en charge

### Sans perte, tous types de fichiers

XZ, Bzip2, Deflate, Brotli, LZ4 et 7-Zip (si la commande `7z` ou `7zz` est
installée). Chaque candidat est décompressé et comparé à l'entrée avant d'être
retenu.

### Images

- **AVIF** : qualités 30, 50, 70 et 85.
- **JPEG XL** : qualités 70, 85, 95 et mode sans perte (`-q 100`).
- **PNG-8** : palette adaptative de 256 couleurs.
- **DjVu** : `cjb2` pour les images bitonales, `c44` pour les images en
  couleurs. Seule la première page d'un DjVu existant est traitée.

### Audio

- **Opus** : 32, 64, 96 et 128 kbps.
- **WMA** : 64, 128 et 192 kbps.
- **AC-3** : 128, 192 et 256 kbps.
- **DTS** : 384, 768 et 1536 kbps.
- **AMR-NB** : 12,2 kbps, mono 8 kHz.
- **AMR-WB** : 23,85 kbps, mono 16 kHz.

Les codecs audio sont décodés en stéréo 48 kHz pour la mesure de qualité. Les
fichiers multicanaux sont mixés en stéréo.

### Vidéo

- **VP8** : CRF 30, 40 et 50, conteneur WebM.
- **VP9** : CRF 28, 32, 36 et 40, conteneur WebM.
- **H.265** : CRF 26, 30 et 34, conteneur MP4.

La piste audio est réencodée en Opus (WebM) ou AAC (MP4) lorsqu'elle existe.

## Seuils de qualité

| Type  | Critères |
|-------|----------|
| Image | MSE ≤ 35, PSNR > 35 dB, SSIM > 0,95 |
| Vidéo | PSNR > 35 dB, SSIM > 0,95 |
| Audio | PSNR > 30 dB |

Le PSNR audio est calculé après alignement du délai introduit par le codec
(WMA, AC-3 et DTS décalent le début du flux décodé). Sans cet alignement, un
bon codec paraîtrait très mauvais.

L'analyse qualité est complète pour les médias de 60 secondes ou moins. En mode
`auto`, au-delà de 60 secondes, un échantillon de 10 secondes est utilisé pour
la vidéo et l'audio. `quality_analysis="off"` désactive la mesure : les
candidats avec perte sont alors acceptés avec un avertissement.

## Guide de lancement

### 1. Ouvrir un terminal dans le projet

```bash
cd /home/ami/Projets/Python/Compresseur
```

Adaptez le chemin si vous avez placé le projet ailleurs.

### 2. Créer l'environnement virtuel (une seule fois)

```bash
python3 -m venv .venv
```

### 3. Activer l'environnement (à chaque nouveau terminal)

Linux / macOS :

```bash
source .venv/bin/activate
```

Windows (PowerShell) :

```powershell
.venv\Scripts\activate
```

**Le prompt doit afficher `(.venv)` devant le curseur.** Si ce n'est pas le cas,
l'activation n'a pas eu lieu : vérifiez que vous êtes dans le dossier du projet
et que le dossier `.venv` existe. Tant que le venv n'est pas activé, `python` et
`streamlit` renvoient `command not found` (sur cette machine, `python` n'existe
pas en dehors du venv).

Si l'activation échoue, utilisez les chemins complets :

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

### 4. Installer les dépendances Python (une seule fois)

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

À refaire après une mise à jour de `requirements.txt`.

Raccourci, une fois le venv créé :

```bash
source .venv/bin/activate && python -m pip install -r requirements.txt && streamlit run app.py
```

### 5. Installer les outils système utiles (facultatif)

Les codecs correspondants sont simplement ignorés s'ils sont absents ; le reste
de l'application continue de fonctionner.

- `ffmpeg` et `ffprobe` : codecs audio et vidéo.
- `7z` ou `7zz` : codec 7-Zip.
- `cjxl` et `djxl` : JPEG XL (paquet `libjxl-tools` sur Ubuntu/Debian).
- `djvulibre-bin` : DjVu (`cjb2`, `c44`, `ddjvu`).

Sur Ubuntu/Debian avec droits administrateur :

```bash
sudo apt-get install ffmpeg libjxl-tools p7zip-full djvulibre-bin
```

#### DjVu sans droits administrateur

Si `sudo` n'est pas disponible, ce script télécharge `djvulibre-bin` et l'extrait
dans `.local/djvulibre` (le moteur l'y cherche automatiquement) :

```bash
bash scripts/setup_djvulibre.sh
```

Il est aussi possible de pointer vers une installation existante :

```bash
export DJVU_BIN_DIR=/chemin/vers/djvulibre/usr/bin
```

Le runtime `libdjvulibre21` doit être présent sur le système ; c'est
généralement le cas, sinon installez-le avec votre gestionnaire de paquets.

### 6. Vérifier les codecs détectés

```bash
python -m compressor methods
```

Cette commande affiche les codecs disponibles. C'est un bon contrôle avant de
lancer l'interface.

### 7. Lancer l'interface web

```bash
streamlit run app.py
```

Streamlit affiche une adresse dans le terminal, généralement
`http://localhost:8501`. Ouvrez-la dans votre navigateur, déposez un fichier
puis cliquez sur **Compresser le fichier**.

Le panneau de résultats propose deux téléchargements : le conteneur `.bin`
(restauration vérifiée par SHA-256) et le fichier compressé natif (`.avif`,
`.br`, `.webm`, …). La tuile « Méthode utilisée » affiche un libellé court ;
le détail complet figure dans une légende. Les tuiles de métriques affichent
les valeurs mesurées par le moteur. L'aperçu du fichier restauré est lu depuis
le conteneur ; JPEG XL et DjVu sont convertis en PNG pour cet aperçu.

Pour utiliser un autre port si le 8501 est occupé :

```bash
streamlit run app.py --server.port 8502
```

Pour arrêter le serveur, appuyez sur `Ctrl+C` dans le terminal.

### 8. Utiliser la ligne de commande (sans interface)

Les commandes sont détaillées dans la section **Ligne de commande** ci-dessous.
Elles fonctionnent avec le même environnement virtuel activé.

### Dépannage rapide

| Symptôme | Solution |
|----------|----------|
| `python: command not found` | Activez le venv (étape 3) ; hors venv, utilisez `python3` ou `.venv/bin/python`. |
| `streamlit: command not found` | Activez le venv (étape 3) puis réinstallez les dépendances (étape 4). |
| `No module named compressor` | Vous n'êtes pas dans le dossier du projet ou le venv n'est pas activé. |
| Un codec est marqué `indisponible` | Installez l'outil système correspondant (étape 5) puis relancez `methods`. |
| Le port 8501 est déjà utilisé | Lancez avec `--server.port 8502`. |
| DjVu reste indisponible | Exécutez `scripts/setup_djvulibre.sh` ou définissez `DJVU_BIN_DIR`. |

## Ligne de commande

```bash
# Lister les codecs détectés
python -m compressor methods

# Compresser une image (choix automatique)
python -m compressor compress photo.jpg --output sortie

# Forcer un codec et un niveau de qualité
python -m compressor compress photo.jpg --codec avif --quality 70 --output sortie

# Compresser un audio avec perte, sans essayer les codecs génériques
python -m compressor compress audio.wav --mode lossy --no-generic --output sortie

# Inspecter et restaurer un conteneur
python -m compressor inspect sortie/photo.jpg.bin
python -m compressor restore sortie/photo.jpg.bin --output restauration
```

Le CLI écrit deux fichiers :

- le média compressé natif, par exemple `photo.avif` ou `notes.txt.xz` ;
- le conteneur `photo.jpg.bin`.

Pour le sans perte, le nom natif reçoit l'extension du codec (`.xz`, `.br`,
`.7z`, etc.). Pour l'avec perte, c'est le format du codec (`.avif`, `.opus`,
`.webm`, etc.).

## API Python

```python
from compressor import (
    CompressionOptions,
    analyze_file,
    compress_file,
    decompress_file,
)

# API compatible avec le front
container, metadata = compress_file(data, "photo.jpg")
restored, filename = decompress_file(container)

# Analyse détaillée de tous les candidats
options = CompressionOptions(mode="auto", quality_analysis="auto")
result = analyze_file(data, "photo.jpg", options)
for candidate in result.candidates:
    print(candidate.codec_id, candidate.size, candidate.passed, candidate.metrics)
```

`metadata["codec"]` est une chaîne lisible pour l'interface, par exemple
`AVIF q50 (avec perte) — PSNR 35.0 dB, SSIM 0.995`. `metadata["codec_id"]`
contient l'identifiant réel utilisé pour la restauration.

## Tests

```bash
python -m unittest -v
```

Les tests couvrent le conteneur v1/v2, la restitution sans perte, les
métadonnées, AVIF, PNG-8, JPEG XL, DjVu, Opus, VP8 et le CLI. Les codecs dont
les outils externes sont absents sont ignorés automatiquement.

## Limites connues

- `app.py` est inchangé ; son texte d'aide mentionne encore l'ancien
  comportement sans perte uniquement.
- Pour un média avec perte, les tuiles affichent les métriques mesurées par le
  moteur pendant la compression (et non une comparaison octet par octet avec
  l'original). Le libellé court de la méthode figure dans la tuile et le détail
  complet dans une légende. L'MSE est masquée pour l'audio et la vidéo car son
  échelle n'est pas comparable à celle des images.
- La prévisualisation navigateur dépend du codec : WMA, AC-3, DTS et AMR ne
  sont pas toujours lisibles dans le navigateur, mais le téléchargement
  fonctionne.
- Les images animées ne passent que par les codecs génériques sans perte.
- Chaque codec et chaque niveau de qualité est essayé : un fichier volumineux
  ou une longue vidéo peut demander plusieurs minutes. Le CLI permet de
  restreindre les candidats avec `--codec`, `--no-generic` et `--mode`.
- Le DjVu ne conserve que la première page.
- Les métriques SSIM image utilisent une implémentation NumPy locale ; les
  valeurs peuvent différer légèrement de ffmpeg.

## Organisation

- `compressor/pipeline.py` : détection, génération des candidats, sélection,
  métadonnées et restauration.
- `compressor/codecs.py` : codecs génériques sans perte.
- `compressor/images.py`, `audio.py`, `video.py` : codecs spécialisés.
- `compressor/container.py` : conteneurs `.bin` v1 et v2.
- `compressor/metrics.py` : MSE, PSNR, SSIM et MAE pour les images.
- `compressor/detect.py` : détection du type de média.
- `compressor/cli.py` : interface `python -m compressor`.
- `compression_core.py` : façade de compatibilité pour `app.py`.
