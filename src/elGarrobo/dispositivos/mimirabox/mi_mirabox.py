import json
import subprocess
import threading
import time
import tempfile
import shutil
import copy
from pathlib import Path
from PIL import Image

from elGarrobo.dispositivos.dispositivo import dispositivo, grupoBotones
from elGarrobo.miLibrerias import ConfigurarLogging

logger = ConfigurarLogging(__name__)


class MiMirabox(dispositivo):
    """Controlador de la Mirabox 293S V3 integrado con ElGarrobo."""

    nombre = "Mirabox 293S"
    modulo = "mirabox"
    tipo = "mirabox"
    archivoConfiguracion = "mirabox.md"

    def __init__(self, dataConfiguracion: dict) -> None:
        super().__init__(dataConfiguracion)

        self.nombre = dataConfiguracion.get("nombre", "Mirabox 293S")
        self.conectado = False

        # Superficies y caché visual
        self.cantidadBotones = 18
        self.desfaseTeclas = 0
        self.listaBotones = None
        self.pausarDibujando = False
        self.rotar = dataConfiguracion.get("rotar", 0)

        # Archivos temporales para imágenes enviadas a Rust
        self.directorioTemporal = None
        self.contadorImagenes = 0

        self.proceso = None
        self.eventoListo = threading.Event()
        self.bloqueoEntrada = threading.Lock()

        self.directorioPaquete = Path(__file__).resolve().parent

        self.archivoImagen = (
            self.directorioPaquete / "assets" / "mirabox_inicio.png"
        )

        self.ejecutable = (
            self.directorioPaquete
            / "bin"
            / "mirabox-test-linux-x86_64"
        )

        # Alternativa exclusiva para ejecutar desde el repositorio.
        self.ejecutableDesarrollo = (
            self.directorioPaquete
            / "rust"
            / "mirabox-test"
            / "target"
            / "release"
            / "mirabox-test"
        )

    def gruposBotones(self) -> list[grupoBotones]:
        """Distribución física de la Mirabox: 3 filas por 6 columnas."""
        return [
            grupoBotones(
                self.nombre,
                3,
                6,
                self.desfaseTeclas + 1,
                self,
            )
        ]

    def accionesCargadas(self) -> None:
        """Reinicia la paginación al cambiar de folder."""
        self.desfaseTeclas = 0
        super().accionesCargadas()

    def paginaActual(self) -> int:
        """Número de página actual."""
        return self.desfaseTeclas // self.cantidadBotones + 1

    def puedeSiguientePagina(self, editando: bool = False) -> bool:
        """Comprueba si existe una página siguiente."""
        extra = self.cantidadBotones if editando else 0

        return (
            self.desfaseTeclas + self.cantidadBotones
            < self.ultimaTecla() + extra
        )

    def puedeAnteriorPagina(self) -> bool:
        """Comprueba si existe una página anterior."""
        return self.desfaseTeclas >= self.cantidadBotones

    def siguientePagina(self, editando: bool = False) -> None:
        """Avanza 18 teclas."""
        if not self.puedeSiguientePagina(editando):
            return

        self.desfaseTeclas += self.cantidadBotones
        self.recargar = True
        self.avisarGui()


    def anteriorPagina(self) -> None:
        """Retrocede 18 teclas."""
        if not self.puedeAnteriorPagina():
            return

        self.desfaseTeclas -= self.cantidadBotones
        self.recargar = True
        self.avisarGui()

    def _obtenerEjecutable(self):
        """Localiza el binario incluido o el de desarrollo."""

        if self.ejecutable.is_file():
            return self.ejecutable

        if self.ejecutableDesarrollo.is_file():
            return self.ejecutableDesarrollo

        logger.error(
            f"Mirabox[{self.nombre}] - No se encontró el controlador Rust."
        )
        return None

    def _leerSalida(self):
        """Recibe los eventos JSON enviados por Rust."""

        proceso = self.proceso

        if proceso is None or proceso.stdout is None:
            return

        for linea in proceso.stdout:
            try:
                evento = json.loads(linea)

                tecla = evento.get("key")
                estado = evento.get("state")

                if not isinstance(tecla, int) or not 0 <= tecla < 18:
                    logger.warning(
                        f"Mirabox[{self.nombre}] - Tecla inválida: {evento}"
                    )
                    continue

                if estado == "PRESIONADA":
                    estadoTecla = self.estadoTecla.PRESIONADA

                elif estado == "LIBERADA":
                    estadoTecla = self.estadoTecla.LIBERADA

                else:
                    logger.warning(
                        f"Mirabox[{self.nombre}] - Estado desconocido: {evento}"
                    )
                    continue

                # Convierte el índice lógico de Rust (0-17)
                # a la numeración de acciones de ElGarrobo (1-18).
                self.buscarAccion(
                    tecla + 1 + self.desfaseTeclas,
                    estadoTecla,
                )                

            except json.JSONDecodeError:
                logger.warning(
                    f"Mirabox[{self.nombre}] - JSON inválido: {linea.strip()}"
                )

            except Exception:
                logger.exception(
                    f"Mirabox[{self.nombre}] - Error procesando evento."
                )

        logger.info(
            f"Mirabox[{self.nombre}] - Finalizó la recepción de eventos."
        )
        
        self.conectado = False

    def _leerDiagnosticos(self):
        """Lee los mensajes de diagnóstico de Rust."""

        proceso = self.proceso

        if proceso is None or proceso.stderr is None:
            return

        for linea in proceso.stderr:
            mensaje = linea.strip()

            if not mensaje:
                continue

            logger.info(f"Mirabox[{self.nombre}] - {mensaje}")

            if "Controlador listo." in mensaje:
                self.eventoListo.set()

    def conectar(self):
        """Inicia el controlador Rust precompilado."""

        if self.proceso is not None and self.proceso.poll() is None:
            logger.info(
                f"Mirabox[{self.nombre}] - El controlador ya está ejecutándose."
            )
            return

        self.conectado = False
        self.eventoListo.clear()

        # Directorio temporal exclusivo para las imágenes de la Mirabox.
        if self.directorioTemporal is None:
            self.directorioTemporal = Path(
                tempfile.mkdtemp(prefix="elgarrobo-mirabox-")
            )

        logger.info(
            f"Mirabox[{self.nombre}] - Iniciando conexión..."
        )

        ejecutable = self._obtenerEjecutable()

        if ejecutable is None:
            self.desconectar()
            return

        if not self.archivoImagen.is_file():
            logger.error(
                f"Mirabox[{self.nombre}] - No se encontró la imagen: "
                f"{self.archivoImagen}"
            )
            self.desconectar()
            return

        try:
            self.proceso = subprocess.Popen(
                [
                    str(ejecutable),
                    "--asset",
                    str(self.archivoImagen),
                ],
                cwd=str(self.directorioPaquete),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )

        except Exception:
            logger.exception(
                f"Mirabox[{self.nombre}] - No se pudo iniciar Rust."
            )
            self.proceso = None
            self.desconectar()
            return

        hiloSalida = threading.Thread(
            name=f"mirabox-salida-{self.nombre}",
            target=self._leerSalida,
            daemon=True,
        )

        hiloDiagnosticos = threading.Thread(
            name=f"mirabox-diagnosticos-{self.nombre}",
            target=self._leerDiagnosticos,
            daemon=True,
        )

        hiloSalida.start()
        hiloDiagnosticos.start()

        # Rust muestra la bienvenida durante cinco segundos.
        # Esperamos a que confirme que ya está listo.
        limite = time.monotonic() + 25

        while time.monotonic() < limite:
            if self.eventoListo.wait(timeout=0.1):
                self.conectado = True
                logger.info(
                    f"Mirabox[{self.nombre}] - Conectada correctamente."
                )
                return

            if self.proceso.poll() is not None:
                logger.error(
                    f"Mirabox[{self.nombre}] - El controlador terminó "
                    f"durante el inicio. Código: {self.proceso.returncode}"
                )
                self.desconectar()
                return

        logger.error(
            f"Mirabox[{self.nombre}] - Tiempo de espera agotado "
            "al iniciar el controlador."
        )

        self.desconectar()

    def enviarComando(self, comando: dict) -> bool:
        """Envía un comando JSON al controlador Rust."""

        proceso = self.proceso

        if (
            proceso is None
            or proceso.poll() is not None
            or proceso.stdin is None
        ):
            logger.warning(
                f"Mirabox[{self.nombre}] - Controlador no disponible."
            )
            return False

        try:
            linea = json.dumps(comando, ensure_ascii=False)

            with self.bloqueoEntrada:
                if proceso.poll() is not None or proceso.stdin.closed:
                    return False

                proceso.stdin.write(linea + "\n")
                proceso.stdin.flush()

            return True

        except (BrokenPipeError, OSError, ValueError):
            logger.exception(
                f"Mirabox[{self.nombre}] - Error enviando comando."
            )
            return False
    
    def actualizarIconoBoton(self, indice: int, accionActual: dict) -> None:
        """Dibuja una superficie y envía su imagen al controlador Rust."""

        tamaños = {
            5: (82, 82),
            11: (82, 82),
            17: (82, 82),
        }
        tamaño = tamaños.get(indice, (95, 95))

        imagen = self.dibujo().dibujar(accionActual, tamaño)

        if imagen is None:
            self.limpiarIcono(indice)
            return

        self.contadorImagenes += 1
        archivo = self.directorioTemporal / (
            f"mirabox-{indice}-{self.contadorImagenes}.png"
        )

        imagen.save(archivo, format="PNG")

        if not self.enviarComando({
            "cmd": "image",
            "key": indice,
            "path": str(archivo),
        }):
            archivo.unlink(missing_ok=True)

    def opcionesDibujo(self, accion) -> tuple:
        """Obtiene las opciones que afectan al dibujo de una superficie."""

        propiedadFolder = self.propiedadFolder

        return copy.deepcopy(
            (
                accion.get("imagen_opciones"),
                accion.get("titulo_opciones"),
                propiedadFolder.aDict() if propiedadFolder is not None else None,
            )
        )

    def actualizarIconos(self) -> None:
        """Actualiza las imágenes de las 18 superficies."""

        if not self.conectado:
            return

        if not self.listaAcciones:
            for indice in range(self.cantidadBotones):
                self.limpiarIcono(indice)

            self.listaBotones = None
            return

        if self.listaBotones is None:
            self.listaBotones = [
                {
                    "imagen": None,
                    "titulo": None,
                    "gif": None,
                    "opciones": None,
                }
                for _ in range(self.cantidadBotones)
            ]

        logger.info(f"Mirabox[Dibujar] {self.nombre}")

        self.pausarDibujando = True

        try:
            for indice in range(self.cantidadBotones):
                acciones = [
                    accion
                    for accion in self.listaAcciones
                    if accion.get("key") == indice + 1 + self.desfaseTeclas
                ]

                if not acciones:
                    self.limpiarIcono(indice)

                    self.listaBotones[indice] = {
                        "imagen": None,
                        "titulo": None,
                        "gif": None,
                        "opciones": None,
                    }
                    continue

                accionActual = acciones[0]
                accionVieja = self.listaBotones[indice]

                dibujo = self.dibujo()
                imagenActual = dibujo.buscarDireccionImagen(accionActual)
                tituloActual = dibujo.buscarTitulo(accionActual)

                # Se compara también la configuración visual del folder.
                opcionesActual = self.opcionesDibujo(accionActual)

                if (
                    imagenActual == accionVieja["imagen"]
                    and tituloActual == accionVieja["titulo"]
                    and opcionesActual == accionVieja["opciones"]
                ):
                    continue

                accionVieja["imagen"] = imagenActual
                accionVieja["titulo"] = tituloActual
                accionVieja["opciones"] = opcionesActual

                self.actualizarIconoBoton(indice, accionActual)

        finally:
            self.pausarDibujando = False

    def actualizar(self) -> None:
        """Actualiza las imágenes cuando cambian las acciones."""

        if self.recargar:
            self.actualizarIconos()

        super().actualizar()

    def limpiarIcono(self, indice: int) -> None:
        """Borra la imagen de una superficie de la Mirabox."""

        self.enviarComando({
            "cmd": "clear",
            "key": indice,
        })

    def desconectar(self):
        """Apaga la pantalla y cierra ordenadamente el controlador Rust."""

        self.conectado = False
        proceso = self.proceso

        if proceso is None:
            if self.directorioTemporal is not None:
                shutil.rmtree(self.directorioTemporal, ignore_errors=True)
                self.directorioTemporal = None

            self.listaBotones = None
            return

        logger.info(
            f"Mirabox[{self.nombre}] - Cerrando controlador..."
        )

        try:
            if proceso.stdin is not None and proceso.poll() is None:
                self.enviarComando({"cmd": "shutdown"})

                # Cerrar stdin comunica a Rust el fin de la entrada.
                with self.bloqueoEntrada:
                    try:
                        if not proceso.stdin.closed:
                            proceso.stdin.close()
                    except (OSError, ValueError):
                        logger.exception(
                            f"Mirabox[{self.nombre}] - Error cerrando stdin."
                        )

            try:
                proceso.wait(timeout=5)

            except subprocess.TimeoutExpired:
                logger.warning(
                    f"Mirabox[{self.nombre}] - El apagado agotó el tiempo. "
                    "Terminando proceso..."
                )
                proceso.terminate()

                try:
                    proceso.wait(timeout=3)

                except subprocess.TimeoutExpired:
                    proceso.kill()
                    proceso.wait(timeout=2)

        except Exception:
            logger.exception(
                f"Mirabox[{self.nombre}] - Error cerrando controlador."
            )

        finally:
            if proceso.stdin is not None:
                try:
                    proceso.stdin.close()
                except Exception:
                    pass

            self.proceso = None

            if self.directorioTemporal is not None:
                shutil.rmtree(self.directorioTemporal, ignore_errors=True)
                self.directorioTemporal = None

            self.listaBotones = None

        logger.info(
            f"Mirabox[{self.nombre}] - Controlador detenido."
        )