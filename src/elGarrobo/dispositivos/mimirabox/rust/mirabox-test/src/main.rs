
use image::DynamicImage;
use mirajazz::{
    device::{list_devices, Device, DeviceQuery},
    error::MirajazzError,
    state::DeviceStateUpdate,
    types::{
        DeviceInput, ImageFormat, ImageMirroring, ImageMode, ImageRotation,
    },
};
use serde_json::Value;
use std::{
    error::Error,
    io::{self, BufRead, Write},
    sync::mpsc,
    thread,
    time::Duration,
};

const QUERY: DeviceQuery =
    DeviceQuery::new(0xFFA0, 1, 0x6603, 0x1014);

// Convierte las posiciones lógicas de ElGarrobo
// a los índices que utiliza la Mirabox.
const OPENDECK_TO_DEVICE: [u8; 18] = [
    12, 9, 6, 3, 0, 15,
    13, 10, 7, 4, 1, 16,
    14, 11, 8, 5, 2, 17,
];

fn process_input(
    input: u8,
    state: u8,
) -> Result<DeviceInput, MirajazzError> {
    const DEVICE_TO_OPENDECK: [usize; 15] = [
        4, 10, 16,
        3, 9, 15,
        2, 8, 14,
        1, 7, 13,
        0, 6, 12,
    ];

    let mut buttons = vec![false; 18];

    if input == 0 {
        return Ok(DeviceInput::ButtonStateChange(buttons));
    }

    let raw_index = (input - 1) as usize;

    if raw_index >= DEVICE_TO_OPENDECK.len() {
        eprintln!("Entrada HID desconocida: {input}");
        return Ok(DeviceInput::NoData);
    }

    let logical_index = DEVICE_TO_OPENDECK[raw_index];
    buttons[logical_index] = state != 0;

    Ok(DeviceInput::ButtonStateChange(buttons))
}

fn enviar_evento(key: u8, state: &str) -> io::Result<()> {
    let stdout = io::stdout();
    let mut salida = stdout.lock();

    writeln!(
        salida,
        "{{\"key\":{},\"state\":\"{}\"}}",
        key,
        state
    )?;

    salida.flush()
}

fn componer_sobre_negro(imagen: DynamicImage) -> DynamicImage {
    let imagen_rgba = imagen.to_rgba8();
    let (ancho, alto) = imagen_rgba.dimensions();

    // Crear un fondo negro completamente opaco.
    let mut fondo = image::RgbaImage::from_pixel(
        ancho,
        alto,
        image::Rgba([0, 0, 0, 255]),
    );

    // Componer la imagen respetando su transparencia.
    image::imageops::overlay(
        &mut fondo,
        &imagen_rgba,
        0,
        0,
    );

    // Convertir a RGB para el envío al dispositivo.
    DynamicImage::ImageRgb8(
        DynamicImage::ImageRgba8(fondo).to_rgb8()
    )
}


// Formato de imagen según la superficie lógica.
fn formato_para_key(key: usize) -> ImageFormat {
    let size = if [5, 11, 17].contains(&key) {
        (82, 82)
    } else {
        (95, 95)
    };

    ImageFormat {
        mode: ImageMode::JPEG,
        size,
        rotation: ImageRotation::Rot90,
        mirror: ImageMirroring::Both,
    }
}

// Divide la imagen panorámica en 18 fragmentos
// y los prepara antes de actualizar el dispositivo.
async fn mostrar_panorama(
    device: &Device,
    path: &str,
) -> Result<(), Box<dyn Error>> {
    let imagen = image::open(path)?.to_rgba8();
    let (ancho, alto) = imagen.dimensions();

    // La distribución del dispositivo tiene proporción 2:1.
    // Recortar al centro para conservar imágenes cuadradas.
    let (x, y, crop_ancho, crop_alto) =
        if ancho as u64 > alto as u64 * 2 {
            let nuevo_ancho = alto * 2;
            ((ancho - nuevo_ancho) / 2, 0, nuevo_ancho, alto)
        } else {
            let nuevo_alto = ancho / 2;
            (0, (alto - nuevo_alto) / 2, ancho, nuevo_alto)
        };

    for key in 0..18usize {
        let columna = key % 6;
        let fila = key / 6;

        let x0 = x + (columna as u32 * crop_ancho) / 6;
        let x1 = x + ((columna as u32 + 1) * crop_ancho) / 6;
        let y0 = y + (fila as u32 * crop_alto) / 3;
        let y1 = y + ((fila as u32 + 1) * crop_alto) / 3;

        let fragmento = image::imageops::crop_imm(
            &imagen,
            x0,
            y0,
            x1 - x0,
            y1 - y0,
        )
        .to_image();

        let device_key = OPENDECK_TO_DEVICE[key];

        device.set_button_image(
            device_key,
            formato_para_key(key),
            DynamicImage::ImageRgba8(fragmento),
        ).await?;
    }

    // Una sola actualización para las 18 superficies.
    device.flush().await?;

    eprintln!("Imagen panorámica enviada a las 18 superficies.");

    Ok(())
}

// Prepara las 18 superficies en negro.
async fn mostrar_negro(
    device: &Device,
) -> Result<(), Box<dyn Error>> {
    for key in 0..18usize {
        let formato = formato_para_key(key);
        let (ancho, alto) = formato.size;

        let negro = image::RgbImage::from_pixel(
            ancho as u32,
            alto as u32,
            image::Rgb([0, 0, 0]),
        );

        let device_key = OPENDECK_TO_DEVICE[key];

        device.set_button_image(
            device_key,
            formato,
            DynamicImage::ImageRgb8(negro),
        ).await?;
    }

    device.flush().await?;

    eprintln!("Las 18 superficies están ahora en negro.");

    Ok(())
}


async fn procesar_comando(
    device: &Device,
    linea: &str,
) -> Result<(), Box<dyn Error>> {
    let comando: Value = match serde_json::from_str(linea) {
        Ok(valor) => valor,
        Err(error) => {
            eprintln!("JSON inválido: {error}");
            return Ok(());
        }
    };

    let accion = comando["cmd"].as_str().unwrap_or("");

    match accion {
        "image" => {
            let key = match comando["key"].as_u64() {
                Some(key) if key < 18 => key as usize,
                _ => {
                    eprintln!("Posición de imagen inválida");
                    return Ok(());
                }
            };

            let path = match comando["path"].as_str() {
                Some(path) => path,
                None => {
                    eprintln!("Falta la ruta de la imagen");
                    return Ok(());
                }
            };

            let image = match image::open(path) {
                Ok(image) => image,
                Err(error) => {
                    eprintln!("No se pudo abrir la imagen: {error}");
                    return Ok(());
                }
            };

            let formato = formato_para_key(key);

            let device_key = OPENDECK_TO_DEVICE[key];

            device
                .set_button_image(
                    device_key,
                    formato,
                    componer_sobre_negro(image),
                )
                .await?;

            device.flush().await?;

            eprintln!(
                "Imagen actualizada: lógica {key}, dispositivo {device_key}"
            );
        }

        "clear" => {
            let key = match comando["key"].as_u64() {
                Some(key) if key < 18 => key as usize,
                _ => {
                    eprintln!("Posición inválida para borrar");
                    return Ok(());
                }
            };

            let device_key = OPENDECK_TO_DEVICE[key];

            device.clear_button_image(device_key).await?;
            device.flush().await?;

            eprintln!("Imagen borrada: posición lógica {key}");
        }

        "brightness" => {
            let value = match comando["value"].as_u64() {
                Some(value) if value <= 100 => value as u8,
                _ => {
                    eprintln!("Brillo inválido: utiliza un valor de 0 a 100");
                    return Ok(());
                }
            };

            device.set_brightness(value).await?;
            eprintln!("Brillo establecido: {value}%");
        }

        "shutdown" => {
            eprintln!("Apagando pantalla de la Mirabox...");

            device.clear_all_button_images().await?;
            device.flush().await?;

            device.set_brightness(0).await?;

            eprintln!("Pantalla apagada correctamente.");
        }

        _ => {
            eprintln!("Comando desconocido: {accion}");
        }
    }

    Ok(())
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    let argumentos: Vec<String> = std::env::args().collect();

    let imagen_inicio = argumentos
        .windows(2)
        .find(|par| par[0] == "--asset")
        .map(|par| par[1].as_str())
        .ok_or("Falta el argumento obligatorio --asset")?;

    eprintln!("Mirabox 293S V3: iniciando controlador...");
    eprintln!("Buscando dispositivo HID...");

    let devices = list_devices(&[QUERY]).await?;

    if devices.is_empty() {
        eprintln!("No se encontró la Mirabox.");
        return Ok(());
    }

    let dev = devices.into_iter().next().unwrap();

    eprintln!(
        "Dispositivo encontrado: {:04X}:{:04X}",
        dev.vendor_id,
        dev.product_id
    );

    eprintln!("Conectando...");

    let device = Device::connect(&dev, 3, 18, 0).await?;

    eprintln!("Conexión establecida.");

    device.set_brightness(50).await?;

    // Limpiar las imágenes predeterminadas del dispositivo.
    eprintln!("Limpiando imágenes anteriores...");

    device.clear_all_button_images().await?;
    device.flush().await?;

    eprintln!("Dispositivo limpio.");

    eprintln!("Mostrando imagen de bienvenida...");

    mostrar_panorama(&device, imagen_inicio).await?;

    // Mantener la bienvenida durante 5 segundos.
    thread::sleep(Duration::from_secs(5));

    eprintln!("Finalizando bienvenida...");

    mostrar_negro(&device).await?;

    let reader = device.get_reader(process_input);

    // Hilo independiente para recibir comandos JSON desde stdin.
    let (tx, rx) = mpsc::channel::<String>();

    thread::spawn(move || {
        let stdin = io::stdin();

        for linea in stdin.lock().lines() {
            match linea {
                Ok(linea) => {
                    if tx.send(linea).is_err() {
                        break;
                    }
                }
                Err(error) => {
                    eprintln!("Error leyendo stdin: {error}");
                    break;
                }
            }
        }
    });

    eprintln!("Controlador listo.");
    eprintln!("Esperando botones y comandos...");

    loop {
        // Lectura HID con espera limitada.
        let updates = reader
            .read(Some(Duration::from_millis(50)))
            .await?;

        for update in updates {
            match update {
                DeviceStateUpdate::ButtonDown(key) => {
                    enviar_evento(key, "PRESIONADA")?;
                }

                DeviceStateUpdate::ButtonUp(key) => {
                    enviar_evento(key, "LIBERADA")?;
                }

                _ => {}
            }
        }

        // Procesar todos los comandos pendientes.
        loop {
            match rx.try_recv() {
                Ok(linea) => {
                    let apagar = serde_json::from_str::<Value>(&linea)
                        .ok()
                        .and_then(|comando| {
                            comando["cmd"].as_str().map(|cmd| cmd == "shutdown")
                        })
                        .unwrap_or(false);

                    match procesar_comando(&device, &linea).await {
                        Ok(()) => {
                            if apagar {
                                eprintln!("Controlador finalizado por shutdown.");
                                return Ok(());
                            }
                        }

                        Err(error) => {
                            eprintln!("Error procesando comando: {error}");

                            if apagar {
                                return Err(error);
                            }
                        }
                    }
                }

                Err(mpsc::TryRecvError::Empty) => break,

                Err(mpsc::TryRecvError::Disconnected) => {
                    eprintln!("Entrada de comandos cerrada.");
                    return Ok(());
                }
            }
        }
    }
}
