"""Imagem (PNG) da 1ª página de um PDF, para mostrar a proposta de verdade na tela de parabéns do onboarding."""
import io


def primeira_pagina_png(caminho_pdf: str, largura: int = 900) -> bytes:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(caminho_pdf)
    try:
        pag = doc[0]
        escala = largura / pag.get_width()
        img = pag.render(scale=escala).to_pil()
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    finally:
        doc.close()
