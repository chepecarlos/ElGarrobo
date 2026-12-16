from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .valoresAccion import valoresAcciones


@dataclass
class propiedadAccion:
    """
    clase de las propiedad de una acción de los atributos que se necesitan
    """

    nombre: str
    atributo: str
    tipo: list[type] = field(default_factory=list)
    obligatorio: bool = False
    descripcion: Optional[str] = None
    ejemplo: Optional[str] = None
    defecto: Optional[Any] = None
    multilinea: bool = False
    "Solo para tipo str: si es True la GUI muestra un área de texto de varias líneas en vez de un input de una línea"
    ruta: bool = False
    "Solo para tipo str: archivo o folder que la acción busca con accion.calcularRuta; la GUI avisa si no existe"
    teclas: bool = False
    "Solo para tipo str: combinación de teclas (ej. ctrl + c); la GUI avisa si alguna no existe y muestra la lista"
    sugerencias: Optional[list[str]] = None
    "Solo para tipo str: la GUI muestra un selector con estos valores y deja escribir otro (ej. impresoras del módulo)"
    ocultar: Optional[list[str]] = None
    "Solo con sugerencias: atributos que la GUI oculta y no guarda si se elige una sugerencia (ej. url y token de la impresora)"
    elementos: Optional[list[propiedadAccion]] = None
    "Solo para tipo list: propiedades de cada elemento, la GUI permite agregar y quitar elementos (ej. impresoras)"

    def __post_init__(self) -> None:
        # Normalizar tipo a lista de tipos
        if not isinstance(self.tipo, list):
            self.tipo = [self.tipo] if self.tipo is not None else []

    def mismoTipo(self, valor: Any) -> bool:
        """Verifica si el tipo del valor coincide con el tipo de la propiedad

        Args:
            valor (Any): El valor a verificar
        Returns:
            bool: True si el tipo coincide, False en caso contrario
        """
        if not self.tipo:
            return True  # Acepta cualquier tipo si no se especifica ninguno
        for tipoActual in self.tipo:
            try:
                if isinstance(valor, tipoActual):
                    return True
            except TypeError:
                # tipoActual no es válido para isinstance(), ignorar
                continue
        return False

    def mismoAtributo(self, atributo) -> bool:
        """Verifica si el atributo coincide con el de la propiedad

        Args:
            atributo (str | valoresAcciones): El atributo a verificar
        Returns:
            bool: True si el atributo coincide, False en caso contrario
        """
        if isinstance(atributo, valoresAcciones):
            return atributo.atributo == self.atributo
        return atributo == self.atributo

    def __eq__(self, propiedad: object) -> bool:
        if isinstance(propiedad, valoresAcciones):
            return propiedad.atributo == self.atributo
        if isinstance(propiedad, propiedadAccion):
            return self.atributo == propiedad.atributo
        return NotImplemented

    def __str__(self) -> str:
        obligatorio: str = "*" if self.obligatorio else ""
        tipos = ", ".join(getattr(t, "__name__", str(t)) for t in self.tipo) if self.tipo else "Any"
        return f"Propiedad: {self.nombre}'{self.atributo}'[{tipos}]{obligatorio}"
