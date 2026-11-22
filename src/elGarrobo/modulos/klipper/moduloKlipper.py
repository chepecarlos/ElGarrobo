import threading
import time
from typing import Any, Optional

import requests

from elGarrobo.modulos.klipper.accionesKlipper import accionCancelarKlipper, accionReimprimirKlipper
from elGarrobo.accionesOOP.accionMQTT import accionMQTT
from elGarrobo.miLibrerias import ConfigurarLogging
from elGarrobo.accionesOOP.herramientas.propiedadAccion import propiedadAccion
from elGarrobo.modulos.modulo import eventoImpresion, eventosImpresion, leerMonitoreo, modulo, propiedadesMonitoreo

logger = ConfigurarLogging(__name__)

_OBJETOS_QUERY = {
    "print_stats": "",
    "virtual_sdcard": "",
    "display_status": "",
    "toolhead": "",
    "extruder": "",
    "heater_bed": "",
}

FASES_KLIPPER = {
    "printing": "imprimiendo",
    "paused": "pausada",
    "complete": "terminada",
    "cancelled": "cancelada",
    "error": "error",
}
"print_stats.state → fase de FASES_IMPRESION; standby y otros son 'inactiva'"


class moduloKlipper(modulo):

    nombre = "Klipper"
    modulo = "estado_klipper"
    acciones = [accionReimprimirKlipper, accionCancelarKlipper]
    descripcion = "Módulo para obtener el estado de una impresora Klipper (Moonraker)"

    archivoConfiguracion = "modulos/estado_klipper.md"
    propiedades = [
        propiedadAccion(
            nombre="Impresoras",
            atributo="impresoras",
            tipo=[list],
            descripcion="Impresoras a monitorear",
            elementos=[
                propiedadAccion(nombre="Nombre", atributo="nombre", tipo=[str], obligatorio=True, ejemplo="ender3"),
                propiedadAccion(
                    nombre="Topic",
                    atributo="topic",
                    tipo=[str],
                    descripcion="Topic MQTT, si no se indica usa el nombre",
                    ejemplo="salon/ender3",
                ),
                propiedadAccion(nombre="URL", atributo="url", tipo=[str], obligatorio=True, ejemplo="http://192.168.1.10:7125"),
                *propiedadesMonitoreo(),
            ],
        )
    ]
    eventos = eventosImpresion(
        "klipper",
        {
            "impresora": "ender3",
            "archivo": "pieza.gcode",
            "progreso": "100.0",
            "capa_actual": "120",
            "capa_total": "120",
            "tiempo_transcurrido": "4980",
            "tiempo_impresion": "1h 23m",
        },
    )

    def __init__(self, dataModulo: dict) -> None:
        super().__init__(dataModulo)
        self.activo = False
        self.hilos: list[threading.Thread] = []

        dataModulo = dataModulo or {}

        impresoras_raw = dataModulo.get("impresoras")
        self.impresoras: list[dict] = impresoras_raw if isinstance(impresoras_raw, list) else []
        self.fases: dict[str, str] = {}
        "impresora → fase en la lectura anterior, para avisar al cambiar"

    def ejecutar(self) -> None:
        """Inicia un hilo de monitoreo por cada impresora configurada."""
        if self.activo:
            return

        if not self.impresoras:
            logger.error(f"Modulo[{self.nombre}] - Sin impresoras configuradas, revisa {self.archivoConfiguracion}")
            return

        logger.info(f"Modulo[{self.nombre}] - {len(self.impresoras)} impresora(s) configuradas")
        self.activo = True
        # Para elegir la impresora del filtro en /eventos
        moduloKlipper.valoresDatos = {"impresora": sorted(str(c.get("nombre", "")).strip() for c in self.impresoras)}
        for config in self.impresoras:
            nombre = str(config.get("nombre", "impresora-desconocida")).strip()
            topic = str(config.get("topic", nombre)).strip()
            url = str(config.get("url", "")).strip()

            if not url:
                logger.warning(f"EstadoKlipper[{nombre}] - Falta 'url', se omite esta impresora")
                continue

            intervalo, intervalo_error, limite_errores_log = leerMonitoreo(config)

            hilo = threading.Thread(
                target=self._monitorear_estado,
                args=(nombre, topic, url, intervalo, intervalo_error, limite_errores_log),
                daemon=True,
                name=f"klipper-{nombre}",
            )
            hilo.start()
            self.hilos.append(hilo)
            logger.info(f"EstadoKlipper[{nombre}] - Monitoreo iniciado cada {intervalo}s en topic '{topic}'")

    def _normalizar_estado(self, status: dict[str, Any]) -> dict[str, str]:
        print_stats = status.get("print_stats", {}) if isinstance(status.get("print_stats"), dict) else {}
        info = print_stats.get("info", {}) if isinstance(print_stats.get("info"), dict) else {}
        virtual_sdcard = status.get("virtual_sdcard", {}) if isinstance(status.get("virtual_sdcard"), dict) else {}
        display_status = status.get("display_status", {}) if isinstance(status.get("display_status"), dict) else {}

        estado_raw = print_stats.get("state")
        estado_texto = str(estado_raw) if estado_raw else "desconocido"

        # display_status trae el M73 del slicer (por tiempo); virtual_sdcard es por bytes del archivo y al
        # inicio se queda atrás (primeras capas lentas), inflando el restante. Sin M73 Klipper usa virtual_sdcard.
        progreso_fraccion = display_status.get("progress")
        if not isinstance(progreso_fraccion, (int, float)):
            progreso_fraccion = virtual_sdcard.get("progress")
        porcentaje = float(progreso_fraccion) * 100 if isinstance(progreso_fraccion, (int, float)) else 0.0

        transcurrido_seg = int(print_stats.get("print_duration") or 0)
        restante_seg = int(transcurrido_seg / porcentaje * (100 - porcentaje)) if porcentaje > 0 else 0

        return {
            "estado": estado_texto,
            "archivo": str(print_stats.get("filename", "")),
            "capa_actual": str(info.get("current_layer") or 0),
            "capa_total": str(info.get("total_layer") or 0),
            "progreso": f"{porcentaje:.1f}",
            "tiempo_transcurrido": str(transcurrido_seg),
            "tiempo_restante": str(restante_seg),
            "tiempo_impresion": self._formatear_tiempo(transcurrido_seg),
            "tiempo_restante_humano": self._formatear_tiempo(restante_seg),
            "motivo": str(print_stats.get("message") or ""),
        }

    def _normalizar_temperaturas(self, status: dict[str, Any]) -> dict[str, str]:
        resultado: dict[str, str] = {}

        extruder = status.get("extruder", {}) if isinstance(status.get("extruder"), dict) else {}
        if isinstance(extruder.get("temperature"), (int, float)):
            resultado["extruder/actual"] = f"{float(extruder['temperature']):.1f}"
        if isinstance(extruder.get("target"), (int, float)):
            resultado["extruder/target"] = f"{float(extruder['target']):.1f}"

        heater_bed = status.get("heater_bed", {}) if isinstance(status.get("heater_bed"), dict) else {}
        if isinstance(heater_bed.get("temperature"), (int, float)):
            resultado["bed/actual"] = f"{float(heater_bed['temperature']):.1f}"
        if isinstance(heater_bed.get("target"), (int, float)):
            resultado["bed/target"] = f"{float(heater_bed['target']):.1f}"

        return resultado

    def _obtener_estado_klipper(self, nombre: str, url: str, silenciar_error: bool = False) -> Optional[dict[str, Any]]:
        base_url = url.rstrip("/")
        endpoint = f"{base_url}/printer/objects/query"

        try:
            response = requests.get(endpoint, params=_OBJETOS_QUERY, timeout=10)
            response.raise_for_status()
            payload = response.json()
            status = payload.get("result", {}).get("status", {})
            return status
        except requests.RequestException as error:
            nivel = logger.debug if silenciar_error else logger.error
            nivel(f"EstadoKlipper[{nombre}] - Error consultando {endpoint}: {error}")
            return None
        except ValueError as error:
            nivel = logger.debug if silenciar_error else logger.error
            nivel(f"EstadoKlipper[{nombre}] - Respuesta JSON inválida: {error}")
            return None

    def _publicar(self, topic: str, sub_topic: str, mensaje: str) -> None:
        topic_completo = f"estado_klipper/{topic}/{sub_topic}"
        accionEnviar = accionMQTT()
        accionEnviar.configurar({"topic": topic_completo, "mensaje": str(mensaje)})
        accionEnviar.ejecutar()

    def _monitorear_estado(
        self,
        nombre: str,
        topic: str,
        url: str,
        intervalo: int,
        intervalo_error: int,
        limite_errores_log: int,
    ) -> None:
        errores_consecutivos = 0

        while self.activo:
            silenciar_error = errores_consecutivos >= limite_errores_log
            try:
                status = self._obtener_estado_klipper(nombre, url, silenciar_error)

                if status:
                    estadoActual = self._normalizar_estado(status)
                    temperaturas = self._normalizar_temperaturas(status)

                    self._publicar(topic, "estado", estadoActual["estado"])
                    self._publicar(topic, "archivo", estadoActual["archivo"])
                    self._publicar(topic, "capa_actual", estadoActual["capa_actual"])
                    self._publicar(topic, "capa_total", estadoActual["capa_total"])
                    self._publicar(topic, "progreso", estadoActual["progreso"])
                    self._publicar(topic, "tiempo_transcurrido", estadoActual["tiempo_transcurrido"])
                    self._publicar(topic, "tiempo_restante", estadoActual["tiempo_restante"])
                    self._publicar(topic, "tiempo_impresion", estadoActual["tiempo_impresion"])
                    self._publicar(topic, "tiempo_restante_humano", estadoActual["tiempo_restante_humano"])

                    for sub_topic, valor in temperaturas.items():
                        self._publicar(topic, f"temperatura/{sub_topic}", valor)

                    self._avisarCambio(nombre, topic, estadoActual)

                    logger.info(
                        f"EstadoKlipper[{nombre}] - "
                        f"Estado: {estadoActual['estado']} | "
                        f"Progreso: {estadoActual['progreso']}% | "
                        f"Capa: {estadoActual['capa_actual']}/{estadoActual['capa_total']} | "
                        f"Transcurrido: {estadoActual['tiempo_impresion']} | "
                        f"Restante: {estadoActual['tiempo_restante_humano']}"
                    )

                    if errores_consecutivos >= limite_errores_log:
                        logger.info(f"EstadoKlipper[{nombre}] - Conexión recuperada")
                    errores_consecutivos = 0
                else:
                    errores_consecutivos += 1
                    if errores_consecutivos == limite_errores_log:
                        logger.warning(f"EstadoKlipper[{nombre}] - {limite_errores_log} errores seguidos, " f"se silencian logs y se reintenta cada {intervalo_error}s")

            except Exception as error:
                errores_consecutivos += 1
                if not silenciar_error:
                    logger.error(f"EstadoKlipper[{nombre}] - Error en monitoreo: {error}")

            time.sleep(intervalo_error if errores_consecutivos >= limite_errores_log else intervalo)

    def _avisarCambio(self, nombre: str, topic: str, estadoActual: dict[str, str]) -> None:
        """Emite klipper/<evento> si la impresora cambió de fase desde la lectura anterior"""
        fase = FASES_KLIPPER.get(estadoActual["estado"], "inactiva")
        evento = eventoImpresion(self.fases.get(nombre), fase)
        self.fases[nombre] = fase
        if evento:
            logger.info(f"EstadoKlipper[{nombre}] - Evento {evento}")
            self._publicar(topic, "eventos", evento)
            self.emitirEvento(f"klipper/{evento}", {"impresora": nombre, **estadoActual})

    def _formatear_tiempo(self, segundos: int) -> str:
        if segundos <= 0:
            return "0m"

        horas = segundos // 3600
        minutos = (segundos % 3600) // 60

        if horas > 0:
            return f"{horas}h {minutos}m"
        return f"{minutos}m"

    def detener(self) -> None:
        """Detiene el monitoreo de todas las impresoras."""
        self.activo = False
        logger.info(f"Modulo[{self.nombre}] - Monitoreo detenido ({len(self.hilos)} hilo(s))")
