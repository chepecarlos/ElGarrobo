"""Editores de propiedades: crea el campo según el tipo, pone y lee su valor y marca errores

Los usan el formulario de acciones, los pasos de secuencia y la configuración de módulos y dispositivos
"""

import difflib
import logging
from pathlib import Path

import yaml
from nicegui import ui

from elGarrobo.accionesOOP import accion
from elGarrobo.accionesOOP.accionTeclas import (
    agruparTeclas,
    ayudaTeclas,
    separarTeclas,
    teclasDesconocidas,
    teclasDisponibles,
)
from elGarrobo.accionesOOP.herramientas.propiedadAccion import propiedadAccion
from elGarrobo.miLibrerias import ConfigurarLogging

logger = ConfigurarLogging(__name__, logging.INFO)


def tipoEditor(propiedad: propiedadAccion) -> str:
    """"bool", "numero", "yaml" (dict/list) o "texto" según los tipos que acepta la propiedad"""
    tipos = set(propiedad.tipo)
    if tipos == {bool}:
        return "bool"
    if tipos and tipos <= {int, float}:
        return "numero"
    if tipos and tipos <= {dict, list}:
        return "yaml"
    return "texto"


def crearEditor(propiedad: propiedadAccion, marca: str) -> ui.element:
    """Crea el editor de una propiedad según su tipo: switch, número, YAML (dict/list) o texto; * si es obligatoria"""
    etiqueta = f"* {propiedad.nombre}" if propiedad.obligatorio else propiedad.nombre
    tipo = tipoEditor(propiedad)
    if tipo == "bool":
        editor = ui.switch(etiqueta, value=bool(propiedad.defecto))
        if propiedad.descripcion:
            editor.tooltip(propiedad.descripcion)
    else:
        if tipo == "numero":
            editor = ui.number(label=etiqueta, placeholder=propiedad.ejemplo, precision=None if float in propiedad.tipo else 0)
        elif tipo == "yaml" or propiedad.multilinea:
            editor = ui.textarea(label=etiqueta, placeholder=propiedad.ejemplo)
        elif propiedad.sugerencias is not None:
            editor = ui.select(list(propiedad.sugerencias), label=etiqueta, with_input=True, new_value_mode="add-unique", clearable=True)
        else:
            editor = ui.input(label=etiqueta, placeholder=propiedad.ejemplo)
        # La ayuda queda visible debajo del campo, no en un aviso que desaparece
        ayuda = propiedad.descripcion or ""
        if propiedad.sugerencias is not None:
            ayuda = f"{ayuda}. Elige de la lista o escribe otro y presiona Enter".lstrip(". ")
        if tipo == "yaml":
            ayuda = f"{ayuda} (en YAML)".strip()
        if ayuda:
            editor.props["hint"] = ayuda
        editor.on_value_change(lambda _, e=editor: marcarError(e, None))
        if propiedad.ruta:
            editor.on_value_change(lambda _, e=editor: avisarRutaFaltante(e))
        if propiedad.teclas:
            editor.on_value_change(lambda _, e=editor: avisarTeclasDesconocidas(e))
            with editor.add_slot("append"):
                nombrar(
                    ui.button(icon="keyboard", on_click=lambda: abrirListaTeclas(editor))
                    .props("flat round dense")
                    .mark("botonTeclas"),
                    "Ver teclas disponibles",
                )
    editor.propiedad = propiedad
    editor.tipoEditor = tipo
    return editor.classes("w-full").mark(marca)


def enlazarOcultos(editores: dict[str, ui.element]) -> None:
    """Oculta los campos de `propiedad.ocultar` mientras se elija una sugerencia (ej. url y token de una impresora del módulo)"""
    porAtributo = {editor.propiedad.atributo: editor for editor in editores.values()}
    for editor in editores.values():
        ocultos = [porAtributo[atributo] for atributo in editor.propiedad.ocultar or [] if atributo in porAtributo]
        if not ocultos:
            continue

        def actualizar(_=None, editor=editor, ocultos=ocultos) -> None:
            visible = editor.value not in (editor.propiedad.sugerencias or [])
            for oculto in ocultos:
                oculto.visible = visible

        editor.on_value_change(actualizar)
        actualizar()


def ponerValor(editor: ui.element, valor) -> None:
    """Muestra en el editor un valor guardado en el .md según el tipo del editor"""
    tipo = getattr(editor, "tipoEditor", "texto")
    if tipo == "yaml":
        editor.value = "" if valor in (None, "") else yaml.safe_dump(valor, allow_unicode=True, sort_keys=False)
    elif tipo == "numero":
        try:
            editor.value = None if valor in (None, "") else float(valor)
        except (TypeError, ValueError):
            # Ej: guardado como texto por una versión vieja de la GUI
            editor.value = None
            marcarError(editor, f"El valor guardado no es un número: {valor}")
    elif tipo == "bool":
        editor.value = bool(valor)
    else:
        if isinstance(editor, ui.select) and valor not in (None, "") and valor not in editor.options:
            # Ej: una impresora que ya no está en el módulo; el select no acepta valores fuera de la lista
            editor.set_options([*editor.options, valor])
        editor.value = valor


def leerValor(editor: ui.element):
    """Valor del editor con el tipo de su propiedad, None si quedó vacío; ValueError si no es válido"""
    propiedad: propiedadAccion = editor.propiedad
    valor = editor.value
    if editor.tipoEditor == "bool":
        # Solo se guarda si cambia el valor por defecto, para no llenar el .md
        return valor if propiedad.obligatorio or valor != bool(propiedad.defecto) else None
    if valor in ("", None):
        return None
    if editor.tipoEditor == "numero":
        return float(valor) if float in propiedad.tipo else int(valor)
    if editor.tipoEditor == "yaml":
        try:
            dato = yaml.safe_load(valor)
        except yaml.YAMLError as error:
            raise ValueError(f"{propiedad.nombre}: YAML con error ({getattr(error, 'problem', error)})")
        if not propiedad.mismoTipo(dato):
            tipos = " o ".join("lista" if t is list else "diccionario" for t in propiedad.tipo)
            raise ValueError(f"{propiedad.nombre}: debe ser {tipos} en YAML")
        return dato
    return valor


def avisarRutaFaltante(editor: ui.element) -> None:
    """Aviso en ámbar bajo el campo si la ruta no existe, buscada igual que en la acción

    Aviso y no error: se puede guardar igual (ej. el archivo se copia después)
    """
    folder = getattr(editor, "folderRuta", None) or "/"
    rutaCompleta = accion.calcularRuta(editor.value, folder=folder) if editor.value else None
    if rutaCompleta is not None and not Path(rutaCompleta).exists():
        editor.props["hint"] = f"No existe: {rutaCompleta}"
        editor.classes(add="aviso-campo")
    else:
        editor.props["hint"] = editor.propiedad.descripcion or ""
        editor.classes(remove="aviso-campo")
    editor.update()


def avisarTeclasDesconocidas(editor: ui.element) -> None:
    """Aviso en ámbar si alguna tecla no existe (pyautogui la ignoraría sin avisar), con la más parecida"""
    desconocidas = teclasDesconocidas(editor.value) if editor.value else []
    if desconocidas:
        disponibles = teclasDisponibles()
        partes = []
        for tecla in desconocidas:
            parecida = difflib.get_close_matches(tecla, disponibles, n=1)
            partes.append(f"{tecla} (¿{parecida[0]}?)" if parecida else tecla)
        editor.props["hint"] = f"No existe: {', '.join(partes)}"
        editor.classes(add="aviso-campo")
    else:
        editor.props["hint"] = editor.propiedad.descripcion or ""
        editor.classes(remove="aviso-campo")
    editor.update()


def alternarTecla(editor: ui.element, tecla: str) -> None:
    """Agrega la tecla al final de la combinación del campo, o la quita si ya está (ej. super o meta si es super)"""
    partes = [parte.strip() for parte in str(editor.value or "").split("+") if parte.strip()]
    sinTecla = [parte for parte in partes if separarTeclas(parte) != separarTeclas(tecla)]
    editor.value = " + ".join(sinTecla if len(sinTecla) < len(partes) else [*partes, tecla])


def abrirListaTeclas(editor: ui.element) -> None:
    """Panel con las teclas disponibles; al tocar una se agrega a la combinación del campo"""
    with ui.dialog() as dialogo, ui.card().classes("w-full max-w-3xl"):
        encabezado(ui.label("Teclas disponibles").classes("text-lg"), 2)
        ui.label("Toca una para agregarla a la combinación, o para quitarla si ya está").classes("text-caption")
        # El panel tapa el campo: aquí se ve lo que se va armando
        with ui.row().classes("items-center gap-2"):
            ui.label().bind_text_from(editor, "value", lambda valor: valor or "(vacía)").classes(
                "text-lg text-bold"
            ).mark("teclasCombinación")
            nombrar(
                ui.button(icon="backspace", on_click=lambda: (editor.set_value(""), pintar()))
                .props("flat round dense")
                .mark("teclasBorrar"),
                "Borrar la combinación",
            )
        botones: dict[str, ui.button] = {}
        for grupo, teclas in agruparTeclas().items():
            encabezado(ui.label(grupo).classes("texto-acento text-bold mt-2"), 3)
            with ui.row().classes("gap-1"):
                for tecla in teclas:
                    botones[tecla] = ui.button(tecla, on_click=lambda t=tecla: (alternarTecla(editor, t), pintar()))
                    botones[tecla].props("dense no-caps").mark(f"tecla-{tecla}")
                    if tecla in ayudaTeclas:
                        botones[tecla].tooltip(ayudaTeclas[tecla])

        def pintar() -> None:
            """Rellena las teclas que ya están en la combinación; solo cambia desde este panel, que tapa el campo"""
            activas = set(separarTeclas(editor.value or ""))
            for tecla, botón in botones.items():
                activa = separarTeclas(tecla)[0] in activas
                botón.props(remove="outline unelevated")
                botón.props(f"{'unelevated' if activa else 'outline'} aria-pressed={str(activa).lower()}")

        pintar()
        ui.button("Cerrar", on_click=dialogo.close).props("flat")
    # Se crea al abrir y se borra al cerrar: no deja cientos de botones escondidos por cada campo
    dialogo.on("hide", dialogo.delete)
    dialogo.open()


def nombrar(elemento: ui.element, texto: str) -> ui.element:
    """Tooltip y nombre accesible (aria-label) para botones de solo ícono"""
    elemento.props["aria-label"] = texto
    return elemento.tooltip(texto)


def encabezado(etiqueta: ui.label, nivel: int) -> ui.label:
    """Título que un lector de pantalla reconoce como encabezado (ui.label es un div)"""
    return etiqueta.props(f"role=heading aria-level={nivel}")


def marcarError(editor: ui.element, mensaje: str | None) -> None:
    """Marca (o limpia con None) el error en el campo; sin validation de nicegui hay que usar las props de Quasar"""
    if getattr(editor, "tipoEditor", None) == "bool" or isinstance(editor, ui.switch):
        return
    # None y no False al limpiar: con error=False Quasar reserva espacio para el mensaje y el campo crece.
    # No quitar la prop, nicegui lee props["error"] al cambiar el valor y daría KeyError
    editor.props["error"] = mensaje is not None or None
    editor.props["error-message"] = mensaje
    editor.update()


def avisarError(editor: ui.element, mensaje: str) -> None:
    """Marca el campo con el error y además lo avisa, por si el campo quedó fuera de la vista"""
    marcarError(editor, mensaje)
    ui.notify(mensaje, type="warning")
    logger.warning(f"Formulario[Error] {mensaje}")


def leerOpciones(editores: dict[str, ui.element], claseAcción: type[accion] | None) -> dict | list:
    """Opciones con el tipo de cada propiedad; marca el campo y lanza ValueError si alguno no es válido"""
    opciones = dict()
    for editor in editores.values():
        if not editor.visible:
            # Lo da otro campo (ej. la impresora elegida trae url y token)
            continue
        propiedad: propiedadAccion = editor.propiedad
        try:
            valor = leerValor(editor)
            if valor is None and propiedad.obligatorio:
                raise ValueError(f"Falta {propiedad.nombre}")
        except ValueError as error:
            avisarError(editor, str(error))
            raise
        if valor is not None:
            opciones[propiedad.atributo] = valor
    # Acciones como secuencia guardan sus opciones en el .md como lista
    atributoLista = getattr(claseAcción, "atributoLista", None)
    if atributoLista:
        return opciones.get(atributoLista, [])
    return opciones


def cargarOpciones(editores: dict[str, ui.element], claseAcción: type[accion], opciones: dict | list) -> None:
    """Pone en los editores las opciones guardadas en el .md"""
    objetoClase = claseAcción()
    if isinstance(opciones, list) and objetoClase.atributoLista:
        opciones = {objetoClase.atributoLista: opciones}
    if isinstance(opciones, dict):
        for propiedad in objetoClase.listaPropiedades:
            if propiedad.atributo in opciones:
                ponerValor(editores.get(propiedad.nombre), opciones[propiedad.atributo])


def campoPropiedad(contenedor: dict, propiedad: propiedadAccion, marca: str, editores: list) -> ui.element:
    """Campo según el tipo de la propiedad; lo escrito se guarda en `contenedor` al momento y vacío quita la clave

    Un atributo con punto va dentro de un dict del archivo, ej. "control.topic" en mqtt.md
    """
    *ruta, atributo = propiedad.atributo.split(".")
    for parte in ruta:
        contenedor = contenedor.setdefault(parte, {})
    valor = contenedor.get(atributo, propiedad.defecto)
    if bool in propiedad.tipo:
        editor = ui.switch(propiedad.nombre, value=bool(valor))
    elif int in propiedad.tipo or float in propiedad.tipo:
        valor = valor if isinstance(valor, (int, float)) else None
        editor = ui.number(propiedad.nombre, value=valor, precision=0 if int in propiedad.tipo else None)
    else:
        secreto = atributo in ("token", "clave", "password", "contrasenna")
        texto = "" if valor is None else str(valor)
        editor = ui.input(
            propiedad.nombre,
            value=texto,
            placeholder=propiedad.ejemplo,
            password=secreto,
            password_toggle_button=secreto,
        )
    if propiedad.descripcion:
        editor.tooltip(propiedad.descripcion)
    editor.mark(f"config-{marca}-{propiedad.atributo}")

    def actualizar(evento, contenedor=contenedor, propiedad=propiedad, atributo=atributo) -> None:
        # Se guarda al escribir para que agregar o quitar elementos (refresh) no pierda lo editado
        if evento.value in (None, ""):
            contenedor.pop(atributo, None)
        else:
            contenedor[atributo] = int(evento.value) if int in propiedad.tipo else evento.value

    editor.on_value_change(actualizar)
    editores.append((propiedad, editor))
    return editor
