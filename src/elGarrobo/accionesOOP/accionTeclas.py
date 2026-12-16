"""Presiona una combinación de teclas"""

import string

import pyautogui

from elGarrobo.miLibrerias import ConfigurarLogging

from .accion import accion, propiedadAccion

Logger = ConfigurarLogging(__name__)

# Nombres de Linux que pyautogui no conoce (los ignora sin avisar)
aliasTeclas = {"super": "win", "meta": "win", "superleft": "winleft", "superright": "winright"}


gruposTeclas = {
    "Modificadores": ["ctrl", "shift", "alt", "super", "ctrlright", "shiftright", "altright", "superright"],
    "Letras": list(string.ascii_lowercase),
    "Números": list(string.digits),
    # Sin el + que separa la combinación
    "Símbolos": list(string.punctuation.replace("+", "")),
    "Navegación": ["up", "down", "left", "right", "home", "end", "pageup", "pagedown"],
    "Edición": ["enter", "tab", "space", "backspace", "delete", "insert", "escape"],
    "Función": [f"f{numero}" for numero in range(1, 25)],
    "Teclado numérico": [f"num{numero}" for numero in range(10)]
    + ["add", "subtract", "multiply", "divide", "decimal", "numlock"],
    "Sistema": ["printscreen", "pause", "capslock", "scrolllock", "apps"],
}
"Grupos del panel de teclas de la GUI, con un solo nombre por tecla (del, esc, pgdn... funcionan pero no salen)"

ayudaTeclas = {"super": "Tecla Windows", "altright": "AltGr", "apps": "Tecla de menú", "enter": "También return"}
"Tooltip de las teclas cuyo nombre no es obvio"


def códigosTeclas() -> dict[str, int]:
    """Código de cada tecla que pyautogui sabe presionar en este sistema, más los alias

    No sale de pyautogui.KEYBOARD_KEYS: en Linux trae teclas sin código (ej. volumeup) o con 0 (ej. separator)
    que se ignoran sin avisar
    """
    mapa = {tecla.lower(): código for tecla, código in pyautogui.platformModule.keyboardMapping.items() if código}
    return mapa | {alias: mapa[tecla] for alias, tecla in aliasTeclas.items() if tecla in mapa}


def teclasDisponibles() -> set[str]:
    """Nombres de las teclas que se pueden presionar, alias incluidos"""
    return set(códigosTeclas())


def separarTeclas(teclas: str | list) -> list[str]:
    """"Ctrl + c" o ["ctrl", "c"] → ["ctrl", "c"], en minúsculas y con los alias de Linux cambiados"""
    lista = teclas.split("+") if isinstance(teclas, str) else teclas
    lista = [str(tecla).strip().lower() for tecla in lista]
    return [aliasTeclas.get(tecla, tecla) for tecla in lista if tecla]


def teclasDesconocidas(teclas: str | list) -> list[str]:
    """Teclas de la combinación que pyautogui ignoraría por no conocerlas"""
    disponibles = teclasDisponibles()
    return [tecla for tecla in separarTeclas(teclas) if tecla not in disponibles]


def agruparTeclas() -> dict[str, list[str]]:
    """Teclas del panel por grupo; los grupos sin teclas en este sistema no salen

    "Otras" junta lo que pyautogui tenga fuera de los grupos, una vez por código, para no perderlo
    """
    códigos = códigosTeclas()
    grupos = {grupo: [tecla for tecla in teclas if tecla in códigos] for grupo, teclas in gruposTeclas.items()}
    mostrados = {códigos[tecla] for teclas in grupos.values() for tecla in teclas}
    grupos["Otras"] = []
    for tecla in sorted(códigos):
        if len(tecla) > 1 and códigos[tecla] not in mostrados:
            grupos["Otras"].append(tecla)
            mostrados.add(códigos[tecla])
    return {grupo: teclas for grupo, teclas in grupos.items() if teclas}


class accionTeclas(accion):
    """Presiona una combinación de teclas"""

    nombre: str = "Teclas"
    comando: str = "teclas"
    categoria = "Teclado y ratón"
    descripcion: str = "Presiona una combinación de teclas, ej. ctrl+c"

    propiedadTeclas: propiedadAccion = propiedadAccion(
        nombre="Teclas",
        tipo=[str, list],
        obligatorio=True,
        atributo="teclas",
        descripcion="teclas a presionar",
        ejemplo="ctrl + c",
        teclas=True,
    )
    "Propiedad para definir las teclas a presionar"

    def __init__(self) -> None:
        super().__init__(self.nombre, self.comando, self.descripcion)

        self.agregarPropiedad(self.propiedadTeclas)

        self.funcion = self.presionarTeclas

    def presionarTeclas(self):
        """presiona teclas"""
        teclas = self.obtenerValor("teclas")

        if teclas is None:
            Logger.info("Teclas[no asignadas]")
            return

        self.presionarListaTeclas(teclas)

    def presionarListaTeclas(self, teclas: str | list):
        desconocidas = teclasDesconocidas(teclas)
        if desconocidas:
            Logger.warning(f"Teclas[no existen] {desconocidas}")
        teclas = separarTeclas(teclas)
        Logger.info(f"Teclas{teclas}")
        for tecla in teclas:
            pyautogui.keyDown(tecla)
        for tecla in reversed(teclas):
            pyautogui.keyUp(tecla)
