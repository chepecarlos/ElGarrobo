"""Diálogo para editar los pasos de una secuencia como bloques en vez de YAML"""

import copy

import yaml
from nicegui import ui

from elGarrobo.accionesOOP import accion
from elGarrobo.accionesOOP.herramientas.propiedadAccion import propiedadAccion
from elGarrobo.dispositivos.migui import tema
from elGarrobo.dispositivos.migui.catalogo import catalogoAcciones
from elGarrobo.dispositivos.migui.dialogos import dialogoPregunta
from elGarrobo.dispositivos.migui.editores import (
    avisarError,
    cargarOpciones,
    crearEditor,
    enlazarOcultos,
    encabezado,
    leerOpciones,
    leerValor,
    nombrar,
    ponerValor,
)


class editorPasos:
    """Abre los pasos del editor YAML de una secuencia como bloques (agregar, editar, borrar, subir/bajar) y al terminar
    los devuelve al editor YAML; se guardan en el .md con el resto del formulario
    """

    def __init__(self, listaClasesAcciones: dict[str, type[accion]]) -> None:
        self.listaClasesAcciones = listaClasesAcciones
        "comando → clase de la acción"
        self.listaNombres: list[str] = []
        "Nombres que muestra el selector de acción"
        self.comandos: dict[str, str] = {}
        "nombre → comando de la acción"
        for claseAcción in listaClasesAcciones.values():
            objetoClase: accion = claseAcción()
            self.listaNombres.append(objetoClase.nombre)
            self.comandos.setdefault(objetoClase.nombre, objetoClase.comando)
        self.pasos: list[dict] = []
        self.pasosIniciales: list[dict] = []
        self.borrado: tuple[int, dict] | None = None
        "Último paso borrado y su lugar, para deshacer"
        "Pasos al abrir el diálogo, para avisar antes de descartar cambios"
        self.editando: int | None = None
        "Índice del paso en el formulario, None si es uno nuevo"
        self.editorYAML: ui.element = None
        "Editor YAML de la secuencia que se llena al terminar"
        self.editorAcción: ui.select | None = None
        "Selector de acción del paso abierto, None si no hay paso abierto"
        self.pasoInicial = None
        "Valores del formulario del paso al abrirlo"
        self.tituloPaso: ui.label = None
        self.pasoAbierto: dict = {}
        "Paso tal como estaba al abrir el formulario"
        self.editorRespuesta: ui.input = None
        "Nombre con el que el paso guarda su resultado en el cajón (secuencia_opciones.respuesta)"
        self.vinculos: dict[str, tuple[ui.button, ui.select]] = {}
        "nombre de la propiedad → botón de vincular y selector del dato del cajón que la llena"
        self.propiedades: ui.column = None
        self.opciones: dict[str, ui.element] = {}
        self.catalogo = catalogoAcciones(listaClasesAcciones)
        "Panel para buscar acciones, lo reusan el formulario y /eventos"

        self.pregunta = dialogoPregunta()
        # persistent: Esc o un clic afuera no descartan los pasos sin preguntar. Con persistent Quasar no emite
        # escape-key, así que Esc se escucha en el diálogo (llega si el foco está adentro)
        with ui.dialog().props("persistent").on("keydown.esc", self.cancelar) as self.dialogo, ui.card().classes("w-full max-w-2xl"):
            encabezado(ui.label("Pasos de la secuencia").classes("text-lg"), 2)
            self.lista = ui.column().classes("w-full gap-1")
            self.formulario = ui.column().classes("w-full")
            with ui.row():
                ui.button("Agregar paso", icon="add", color=tema.colorOscuro, on_click=lambda: self.editar(None)).mark("botonAgregarPaso")
                ui.button("Cancelar", on_click=self.cancelar).props("flat").mark("botonCancelarPasos")
                ui.button("Listo", icon="check", color=tema.colorOscuro, on_click=self.terminar).mark("botonListoPasos")

    def agregarBoton(self, editor: ui.element, marca: str = "botonEditarPasos") -> ui.button:
        """Botón "Editar pasos (N)" en lugar del YAML de la secuencia, que queda escondido y es lo que se guarda"""
        editor.classes("hidden")
        boton = ui.button(icon="view_list", color=tema.colorOscuro, on_click=lambda: self.abrir(editor)).classes("w-full").mark(marca)

        def contar(_=None) -> None:
            try:
                pasos = leerValor(editor) or []
            except ValueError:
                pasos = []
            boton.text = f"Editar pasos ({len(pasos)})"

        editor.on_value_change(contar)
        contar()
        return boton

    def abrir(self, editor: ui.element) -> None:
        """Abre los pasos del editor YAML de la secuencia como bloques"""
        try:
            pasos = leerValor(editor) or []
        except ValueError as error:
            avisarError(editor, str(error))
            return
        self.editorYAML = editor
        self.pasos = copy.deepcopy(pasos)
        self.pasosIniciales = copy.deepcopy(pasos)
        self.borrado = None
        self.cerrarPaso()
        self.dibujar()
        self.dialogo.open()

    def terminar(self) -> None:
        """Devuelve los pasos al editor YAML (con el paso abierto si cambió); se guardan en el .md con el resto del formulario"""
        if self.pasoCambiado() and not self.guardar():
            return
        ponerValor(self.editorYAML, self.pasos)
        self.dialogo.close()

    def estadoPaso(self) -> tuple:
        return self.editorAcción.value, {nombre: editor.value for nombre, editor in self.opciones.items()}, self.editorRespuesta.value, self.datosUsados()

    def pasoCambiado(self) -> bool:
        return self.editorAcción is not None and self.estadoPaso() != self.pasoInicial

    def cancelar(self) -> None:
        """Cierra sin devolver los pasos, o antes pregunta si hay cambios"""
        if self.pasos == self.pasosIniciales and not self.pasoCambiado():
            self.dialogo.close()
            return
        self.pregunta.preguntar("Hay cambios sin guardar en los pasos. ¿Descartarlos?", "Descartar", self.dialogo.close)

    def dibujar(self) -> None:
        """Un bloque por paso con su acción, un resumen de sus opciones y botones para ordenar, editar y borrar"""
        self.lista.clear()
        with self.lista:
            if not self.pasos and self.borrado is None:
                ui.label("Sin pasos, agrega uno").classes("text-xs")
            if self.tituloPaso is not None and self.editando is not None:
                self.tituloPaso.text = f"Paso {self.editando + 1}"
            guardados: set[str] = set()
            "Datos que dejan en el cajón los pasos de arriba"
            for i, paso in enumerate(self.pasos):
                if self.borrado and self.borrado[0] == i:
                    self.filaBorrado()
                resumen = self.resumenPaso(paso)
                usa, guarda = self.datosCajon(paso)
                faltan = [nombre for nombre in usa.values() if nombre not in guardados]
                if guarda:
                    guardados.add(guarda)
                with ui.card().classes("w-full p-2").mark(f"paso-{i}"):
                    with ui.row().classes("w-full items-center no-wrap gap-2"):
                        ui.label(f"{i + 1}.").classes("font-bold")
                        with ui.column().classes("gap-0 grow min-w-0"):
                            ui.label(self.nombrePaso(paso))
                            ui.label(resumen).classes("text-xs truncate w-full").tooltip(resumen)
                            if faltan:
                                lista = ", ".join(f"«{nombre}»" for nombre in faltan)
                                with ui.row().classes("items-center gap-1 no-wrap text-xs").style("color: var(--color-aviso-texto)").mark(f"avisoCajon-{i}"):
                                    ui.icon("warning", size="xs")
                                    ui.label(f"Ningún paso anterior guarda {lista}")
                        with ui.button_group().props("flat"):
                            nombrar(ui.button(icon="arrow_upward", on_click=lambda i=i: self.mover(i, -1)).props(f"flat {'disable' if i == 0 else ''}").mark(f"subirPaso-{i}"), "Subir paso")
                            nombrar(ui.button(icon="arrow_downward", on_click=lambda i=i: self.mover(i, 1)).props(f"flat {'disable' if i == len(self.pasos) - 1 else ''}").mark(f"bajarPaso-{i}"), "Bajar paso")
                            nombrar(ui.button(icon="edit", on_click=lambda i=i: self.editar(i)).props("flat").mark(f"editarPaso-{i}"), "Editar paso")
                            nombrar(ui.button(icon="delete", color=tema.colorPeligro, on_click=lambda i=i: self.borrar(i)).props("flat").mark(f"borrarPaso-{i}"), "Borrar paso")
            if self.borrado and self.borrado[0] == len(self.pasos):
                self.filaBorrado()

    def nombrePaso(self, paso: dict) -> str:
        claseAcción = self.listaClasesAcciones.get(paso.get("accion"))
        return claseAcción().nombre if claseAcción else paso.get("accion")

    def resumenPaso(self, paso: dict) -> str:
        """Opciones del paso con el nombre de cada propiedad: "Mensaje: Re-imprimir · Tiempo: 30" """
        opciones = paso.get("opciones")
        claseAcción = self.listaClasesAcciones.get(paso.get("accion"))
        objetoClase: accion | None = claseAcción() if claseAcción else None
        if isinstance(opciones, list) and objetoClase and objetoClase.atributoLista:
            opciones = {objetoClase.atributoLista: opciones}
        partes, textos = [], {}
        if opciones and not isinstance(opciones, dict):
            # ponytail: sin clase o en un formato raro se muestra el YAML tal cual
            partes.append(yaml.safe_dump(opciones, allow_unicode=True, default_flow_style=True, width=1000).strip())
        else:
            textos = {atributo: self.textoValor(valor) for atributo, valor in (opciones or {}).items()}
        usa, guarda = self.datosCajon(paso)
        # Al ejecutar, el dato del cajón reemplaza lo que tenga la opción
        textos.update({atributo: f"← «{nombre}»" for atributo, nombre in usa.items()})
        nombres = {propiedad.atributo: propiedad.nombre for propiedad in objetoClase.listaPropiedades} if objetoClase else {}
        partes += [f"{nombres.get(atributo, atributo)}: {texto}" for atributo, texto in textos.items()]
        if guarda:
            partes.append(f"→ guarda «{guarda}»")
        return " · ".join(partes)

    @staticmethod
    def datosCajon(paso: dict) -> tuple[dict[str, str], str | None]:
        """Cajón del paso: {opción que llena: dato que toma} y el nombre con el que guarda su resultado

        Igual que elGarrobo.solicitaSecuencia: solicita_cambiar da otro nombre a la opción, en listas par a par
        """
        secuenciaOpciones = paso.get("secuencia_opciones") or {}
        solicita = secuenciaOpciones.get("solicita")
        cambiar = secuenciaOpciones.get("solicita_cambiar")
        if isinstance(solicita, list):
            usa = dict(zip(cambiar if isinstance(cambiar, list) else solicita, solicita))
        else:
            usa = {cambiar or solicita: solicita} if solicita else {}
        return usa, secuenciaOpciones.get("respuesta")

    @staticmethod
    def textoValor(valor) -> str:
        if isinstance(valor, bool):
            return "Sí" if valor else "No"
        if isinstance(valor, list) and all(isinstance(v, (str, int, float)) for v in valor):
            return ", ".join(str(v) for v in valor)
        if isinstance(valor, list):
            return f"{len(valor)} elementos"
        if isinstance(valor, dict):
            return yaml.safe_dump(valor, allow_unicode=True, default_flow_style=True, width=1000).strip()
        texto = str(valor)
        # Textos de varias líneas (ej. escribir texto): solo la primera
        return texto.split("\n")[0] + (" …" if "\n" in texto else "")

    def filaBorrado(self) -> None:
        """Fila en el lugar del paso borrado para deshacerlo; role=status para que el lector de pantalla lo anuncie"""
        with ui.row().classes("w-full items-center no-wrap gap-2 px-2").props("role=status").mark("pasoBorrado"):
            ui.label(f"Borraste «{self.nombrePaso(self.borrado[1])}»").classes("grow text-sm opacity-70")
            ui.button("Deshacer", icon="undo", on_click=self.deshacer).props("flat").mark("botonDeshacerPaso")

    def mover(self, i: int, cambio: int) -> None:
        """Cambia el paso de lugar; el paso abierto sigue abierto con su nuevo número"""
        self.pasos[i], self.pasos[i + cambio] = self.pasos[i + cambio], self.pasos[i]
        # Con el orden cambiado ya no queda claro dónde iba el paso borrado
        self.borrado = None
        if self.editando in (i, i + cambio):
            self.editando = i + cambio if self.editando == i else i
        self.dibujar()

    def borrar(self, i: int) -> None:
        """Borra el paso y deja deshacerlo; el paso abierto solo se cierra si es el borrado"""
        self.borrado = (i, self.pasos.pop(i))
        if self.editando == i:
            self.cerrarPaso()
        elif self.editando is not None and self.editando > i:
            self.editando -= 1
        self.dibujar()

    def deshacer(self) -> None:
        """Devuelve el último paso borrado a su lugar"""
        i, paso = self.borrado
        self.borrado = None
        self.pasos.insert(i, paso)
        if self.editando is not None and self.editando >= i:
            self.editando += 1
        self.dibujar()

    def cerrarPaso(self) -> None:
        self.formulario.clear()
        self.editando = None
        self.editorAcción = None
        self.tituloPaso = None
        self.editorRespuesta = None
        self.vinculos = {}

    def editar(self, i: int | None) -> None:
        """Abre el formulario del paso, o antes pregunta si descartar los cambios del paso abierto"""
        if self.pasoCambiado():
            self.pregunta.preguntar("Hay cambios sin guardar en el paso abierto. ¿Descartarlos?", "Descartar", lambda: self.abrirPaso(i))
            return
        self.abrirPaso(i)

    def abrirPaso(self, i: int | None) -> None:
        """Formulario de un paso (None para uno nuevo): acción y sus opciones con los mismos editores del formulario"""
        self.cerrarPaso()
        self.editando = i
        paso = self.pasos[i] if i is not None else {}
        self.pasoAbierto = paso
        comando = paso.get("accion")
        claseAcción = self.listaClasesAcciones.get(comando)
        nombres = self.listaNombres + ([comando] if comando and claseAcción is None else [])
        with self.formulario:
            ui.separator()
            self.tituloPaso = ui.label(f"Paso {i + 1}" if i is not None else "Paso nuevo").classes("font-bold")
            # add-unique: se puede escribir el comando de una acción sin clase OOP (ej. obs_escena)
            self.editorAcción = (
                ui.select(nombres, with_input=True, new_value_mode="add-unique", label="Acción", value=claseAcción().nombre if claseAcción else comando, on_change=lambda: self.mostrarOpciones(None))
                .classes("w-full")
                .mark("editorAcciónPaso")
            )
            self.catalogo.agregarBoton(self.editorAcción)
            self.propiedades = ui.column().classes("w-full")
            self.editorRespuesta = ui.input("Guardar resultado como", value=self.datosCajon(paso)[1] or "").classes("w-full").mark("editorRespuestaPaso")
            self.editorRespuesta.props["hint"] = "Nombre para usar el resultado de este paso en los siguientes (déjalo vacío si no hace falta)"
            with ui.row():
                ui.button("Guardar paso", icon="check", color=tema.colorOscuro, on_click=self.guardar).mark("botonGuardarPaso")
                ui.button("Cancelar", on_click=self.cerrarPaso).props("flat")
        self.mostrarOpciones(paso.get("opciones"))
        self.pasoInicial = self.estadoPaso()

    def comando(self) -> str | None:
        valor = self.editorAcción.value
        return self.comandos.get(valor) or valor

    def mostrarOpciones(self, opciones: dict | list | None) -> None:
        """Editores de las opciones del paso; las acciones sin clase OOP se editan en YAML"""
        claseAcción = self.listaClasesAcciones.get(self.comando())
        self.propiedades.clear()
        self.vinculos = {}
        with self.propiedades:
            if claseAcción is None:
                propiedad = propiedadAccion("Opciones", "opciones", tipo=[dict, list])
                self.opciones = {propiedad.nombre: crearEditor(propiedad, "opción-paso-Opciones")}
                ponerValor(self.opciones[propiedad.nombre], opciones)
                return
            usa = self.datosCajon(self.pasoAbierto)[0]
            guardados = self.guardadosAntes(self.editando)
            self.opciones = {}
            for propiedad in claseAcción().listaPropiedades:
                nombre, dato = propiedad.nombre, usa.get(propiedad.atributo)
                with ui.row().classes("w-full items-start no-wrap gap-1"):
                    self.opciones[nombre] = crearEditor(propiedad, f"opción-paso-{nombre}").classes("min-w-0")
                    # El selector deja escribir un nombre que guarde un paso que todavía no existe (la lista avisa)
                    selector = (
                        ui.select(sorted(set(guardados) | ({dato} if dato else set())), value=dato, label=f"{nombre} ← dato de un paso anterior", with_input=True, new_value_mode="add-unique")
                        .classes("w-full min-w-0")
                        .mark(f"cajon-paso-{nombre}")
                    )
                    selector.props["hint"] = "Al ejecutar, esta opción toma el dato que guardó un paso anterior"
                    boton = nombrar(ui.button(icon="link", color=None, on_click=lambda n=nombre: self.vincular(n, not self.vinculos[n][1].visible)).classes("shrink-0 self-center").mark(f"vincular-paso-{nombre}"), f"{nombre}: usar dato de un paso anterior")
                self.vinculos[nombre] = (boton, selector)
            enlazarOcultos(self.opciones)
            for nombre, editor in self.opciones.items():
                self.vincular(nombre, editor.propiedad.atributo in usa)
        if opciones:
            cargarOpciones(self.opciones, claseAcción, opciones)

    def guardadosAntes(self, i: int | None) -> list[str]:
        """Datos que guardan en el cajón los pasos antes del paso i (todos si es uno nuevo, que va al final)"""
        pasos = self.pasos if i is None else self.pasos[:i]
        return sorted({guarda for paso in pasos if (guarda := self.datosCajon(paso)[1])})

    def vincular(self, nombre: str, activo: bool) -> None:
        """Cambia la opción entre valor fijo y dato de un paso anterior; el editor escondido no se valida ni se guarda"""
        boton, selector = self.vinculos[nombre]
        self.opciones[nombre].set_visibility(not activo)
        selector.set_visibility(activo)
        # tema.colorOscuro es de Tailwind (clase bg-), por eso se pone como clase y no con la prop color de Quasar
        relleno = f"bg-{tema.colorOscuro} text-white"
        if activo:
            boton.classes(add=relleno)
        else:
            boton.classes(remove=relleno)
        boton.props(add="flat")
        boton.props["aria-pressed"] = "true" if activo else "false"
        boton.update()

    def datosUsados(self) -> dict[str, str]:
        """{atributo de la opción: dato del cajón} de las opciones que toman su valor de un paso anterior"""
        return {
            self.opciones[nombre].propiedad.atributo: selector.value
            for nombre, (_, selector) in self.vinculos.items()
            if selector.visible and selector.value
        }

    def ponerSolicita(self, secuenciaOpciones: dict) -> None:
        """Escribe solicita / solicita_cambiar con las opciones vinculadas, en el formato que lee elGarrobo.solicitaSecuencia

        Conserva el orden del .md y los datos que van a opciones sin editor (ej. claves que la acción no declara)
        """
        usaAntes = self.datosCajon(self.pasoAbierto)[0]
        conEditor = {editor.propiedad.atributo for editor in self.opciones.values()}
        usados = self.datosUsados()
        usa = {atributo: dato for atributo, dato in usaAntes.items() if atributo not in conEditor or atributo in usados}
        usa.update(usados)
        secuenciaOpciones.pop("solicita", None)
        secuenciaOpciones.pop("solicita_cambiar", None)
        if len(usa) == 1:
            ((atributo, dato),) = usa.items()
            secuenciaOpciones["solicita"] = dato
            if atributo != dato:
                secuenciaOpciones["solicita_cambiar"] = atributo
        elif usa:
            secuenciaOpciones["solicita"] = list(usa.values())
            if any(atributo != dato for atributo, dato in usa.items()):
                secuenciaOpciones["solicita_cambiar"] = list(usa)

    def guardar(self) -> bool:
        """Guarda el paso abierto en la lista; False si falta algo o un campo no es válido"""
        comando = self.comando()
        if not comando:
            avisarError(self.editorAcción, "Falta elegir la acción")
            return False
        claseAcción = self.listaClasesAcciones.get(comando)
        try:
            opciones = leerOpciones(self.opciones, claseAcción)
        except ValueError:
            return False
        if claseAcción is None and isinstance(opciones, dict):
            # Sin clase OOP: el único editor es el YAML de mostrarOpciones
            opciones = opciones.get("opciones")
        # Se copian las claves extra del paso (ej. secuencia_opciones)
        paso = dict(self.pasos[self.editando]) if self.editando is not None else {}
        paso["accion"] = comando
        paso.pop("opciones", None)
        if opciones:
            paso["opciones"] = opciones
        secuenciaOpciones = dict(paso.get("secuencia_opciones") or {})
        if claseAcción is not None:
            self.ponerSolicita(secuenciaOpciones)
        respuesta = (self.editorRespuesta.value or "").strip()
        if respuesta:
            secuenciaOpciones["respuesta"] = respuesta
        else:
            secuenciaOpciones.pop("respuesta", None)
        paso.pop("secuencia_opciones", None)
        if secuenciaOpciones:
            paso["secuencia_opciones"] = secuenciaOpciones
        if self.editando is None:
            self.pasos.append(paso)
        else:
            self.pasos[self.editando] = paso
        self.cerrarPaso()
        self.dibujar()
        return True
