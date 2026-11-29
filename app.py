import mimetypes
from io import BytesIO
from pathlib import Path

import streamlit as st
from PIL import Image

from compression_core import (
    CompressionError,
    available_codecs,
    compress_file,
    decompress_file,
    native_output,
    preview_image,
)


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("octets", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            return f"{value:,.0f} {unit}" if unit == "octets" else f"{value:,.2f} {unit}"
        value /= 1024
    return f"{size:,} octets"


def image_details(data: bytes) -> tuple[int, int, str] | None:
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        with Image.open(BytesIO(data)) as image:
            return image.width, image.height, image.format or "Image"
    except (OSError, ValueError):
        return None


def render_preview(data: bytes, filename: str) -> None:
    mime_type, _ = mimetypes.guess_type(filename)
    preview = preview_image(data, filename) or data
    if image_details(preview):
        st.image(preview, caption=filename, use_container_width=True)
        return
    if mime_type and mime_type.startswith("audio/"):
        st.audio(data, format=mime_type)
        return
    if mime_type and mime_type.startswith("video/"):
        st.video(data, format=mime_type)
        return

    text_extensions = {".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml", ".py", ".html", ".css", ".js"}
    if (mime_type and (mime_type.startswith("text/") or mime_type == "application/json")) or Path(filename).suffix.lower() in text_extensions:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if text and "\0" not in text:
            st.code(text[:4000], language="text")
            if len(text) > 4000:
                st.caption("Aperçu limité aux 4 000 premiers caractères.")
            return

    st.caption(f"Aperçu générique — {mime_type or 'type de fichier inconnu'}")
    if data:
        st.code(data[:64].hex(" "), language="text")
        st.caption("Premiers octets du fichier, en hexadécimal.")
    else:
        st.caption("Fichier vide.")


st.set_page_config(page_title="Compresseur de fichiers", page_icon="🗜️", layout="wide")
st.title("Plateforme de compression de fichiers")
st.write(
    "Importez un fichier : les codecs sans perte disponibles sont comparés, "
    "puis le résultat le plus compact est proposé dans un conteneur `.bin`. "
    "Le texte et tous les autres fichiers peuvent ainsi être restaurés à l'identique."
)

with st.expander("Formats et méthodes pris en charge"):
    st.markdown(
        """
        **Compression générique sans perte :** XZ, Bzip2, Deflate, Brotli et LZ4 ;
        7-Zip est aussi essayé lorsque le programme `7z` ou `7zz` est installé.
        Chaque résultat candidat est décompressé et comparé à l'original avant
        d'être retenu.

        **Méthodes spécialisées :** Opus, WMA, AC-3, DTS, AMR, AVIF, DjVu, VP9,
        JPEG XC, PNG-8, H.265 et VP8 ciblent des types de médias précis. Elles ne
        peuvent pas remplacer un compresseur universel pour n'importe quel fichier.
        Cette version privilégie une archive `.bin` réversible et n'applique donc
        pas de réencodage audio/vidéo avec perte.
        """
    )

codecs = available_codecs()
st.caption("Codecs génériques détectés : " + ", ".join(codecs))

uploaded = st.file_uploader("Insérer un fichier", type=None)
if uploaded is not None:
    original = uploaded.getvalue()
    st.subheader("Comparaison des fichiers")
    left, right = st.columns(2)

    with left:
        st.markdown("#### Fichier original")
        st.write(f"**Nom :** {uploaded.name}")
        st.write(f"**Taille :** {format_size(len(original))}")
        render_preview(original, uploaded.name)

    with right:
        st.markdown("#### Fichier compressé (.bin)")
        st.caption("L'aperçu ci-dessous est lu depuis les données contenues dans le `.bin`.")

    if st.button("Compresser le fichier", type="primary"):
        try:
            compressed, metadata = compress_file(original, uploaded.name)
            restored, restored_name = decompress_file(compressed)
        except CompressionError as error:
            st.error(str(error))
        else:
            st.session_state["compression_result"] = {
                "data": compressed,
                "metadata": metadata,
                "original": original,
                "filename": uploaded.name,
                "restored": restored,
                "restored_name": restored_name,
            }

    result = st.session_state.get("compression_result")
    if result is not None and result["original"] == original and result["filename"] == uploaded.name:
        metadata = result["metadata"]
        compressed_size = int(metadata["compressed_size"])
        saved = len(original) - compressed_size
        with right:
            st.write(f"**Nom :** {Path(uploaded.name).name}.bin")
            st.write(f"**Taille :** {format_size(compressed_size)}")
            if len(original):
                st.write(f"**Taille relative :** {compressed_size / len(original) * 100:.1f} % de l'original")
            if saved > 0:
                st.success(f"{format_size(saved)} économisés.")
            elif saved == 0:
                st.info("La taille est identique après ajout du conteneur.")
            else:
                st.info(f"Le conteneur ajoute {format_size(-saved)} : le fichier est déjà compact ou peu compressible.")
            st.download_button(
                "Télécharger le fichier compressé (.bin)",
                data=result["data"],
                file_name=f"{Path(uploaded.name).name}.bin",
                mime="application/octet-stream",
                use_container_width=True,
            )
            native_data, native_name = native_output(result["data"])
            st.download_button(
                "Télécharger le fichier compressé natif",
                data=native_data,
                file_name=Path(native_name).name,
                mime="application/octet-stream",
                use_container_width=True,
            )
            st.caption(
                f"Fichier natif : {native_name}. Le `.bin` contient les "
                "métadonnées et permet une restauration vérifiée par SHA-256."
            )
            st.markdown("**Aperçu du contenu récupérable**")
            render_preview(result["restored"], result["restored_name"])

        details = image_details(original)
        lossless_image = details is not None and result["restored"] == original
        stored_metrics = metadata.get("metrics") or {}
        if lossless_image:
            metric_values = {
                "MSE": "0",
                "PSNR": "∞ dB",
                "SSIM": "1,000",
                "MAE": "0",
            }
        elif stored_metrics:
            mse = stored_metrics.get("mse")
            psnr = stored_metrics.get("psnr")
            ssim = stored_metrics.get("ssim")
            mae = stored_metrics.get("mae")
            metric_values = {
                # L'MSE audio est calculée sur des échantillons PCM 16 bits :
                # sa valeur n'est pas comparable à l'MSE d'une image.
                "MSE": (
                    "N/A"
                    if mse is None
                    or metadata.get("media_type") in ("audio", "video")
                    else f"{mse:.2f}"
                ),
                "PSNR": (
                    "∞ dB"
                    if psnr is None and mse == 0
                    else ("N/A" if psnr is None else f"{psnr:.1f} dB")
                ),
                "SSIM": "N/A" if ssim is None else f"{ssim:.3f}",
                "MAE": "N/A" if mae is None else f"{mae:.2f}",
            }
        else:
            metric_values = {
                "MSE": "N/A",
                "PSNR": "N/A",
                "SSIM": "N/A",
                "MAE": "N/A",
            }

        st.subheader("Paramètres du résultat compressé")
        parameter_columns = st.columns(5)
        parameter_columns[0].metric(
            "Méthode utilisée",
            metadata.get("codec_short") or str(metadata["codec"]),
        )
        parameter_columns[1].metric("MSE", metric_values["MSE"])
        parameter_columns[2].metric("PSNR", metric_values["PSNR"])
        parameter_columns[3].metric("SSIM", metric_values["SSIM"])
        parameter_columns[4].metric("MAE", metric_values["MAE"])
        if metadata.get("codec_short"):
            st.caption(f"Méthode détaillée : {metadata['codec']}")

        if lossless_image:
            st.success("Seuils atteints : MSE ≤ 35, PSNR > 35 dB et SSIM > 0,95.")
            st.caption(
                f"Image détectée : {details[0]} × {details[1]} pixels ({details[2]}). "
                "Les valeurs sont calculées après restauration du .bin ; "
                "l'égalité exacte avec l'original donne MSE = 0, MAE = 0, "
                "PSNR infini et SSIM = 1."
            )
        elif stored_metrics:
            st.success(
                "Seuils de qualité appliqués lors de la sélection du codec ; "
                "métriques mesurées pendant la compression."
            )
            st.caption(
                "Ces valeurs proviennent de l'analyse du codec choisi. "
                "La restauration d'un média avec perte fournit le fichier "
                f"compressé ({Path(result['restored_name']).name}), "
                "pas les octets d'origine."
            )
        else:
            st.info(
                "La méthode utilisée est indiquée pour tous les fichiers. "
                "MSE, PSNR, SSIM et MAE sont des métriques de qualité d'image "
                "et ne s'appliquent pas à ce type de fichier."
            )

        with st.expander("Restaurer un fichier .bin ultérieurement"):
            restore_upload = st.file_uploader(
                "Insérer un fichier .bin", type=["bin"], key="restore_upload"
            )
            if restore_upload is not None:
                try:
                    restored, restored_name = decompress_file(restore_upload.getvalue())
                except CompressionError as error:
                    st.error(str(error))
                else:
                    st.success("Fichier restauré et vérifié.")
                    st.download_button(
                        "Télécharger le fichier restauré",
                        data=restored,
                        file_name=Path(restored_name).name,
                        mime="application/octet-stream",
                    )
