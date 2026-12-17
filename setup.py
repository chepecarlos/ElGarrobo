import platform
import shutil
import subprocess
import sys
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py
from wheel.bdist_wheel import bdist_wheel


ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "src/elGarrobo/dispositivos/mimirabox"
CARGO_MANIFEST = PACKAGE / "rust/mirabox-test/Cargo.toml"
SOURCE_BINARY = PACKAGE / "rust/mirabox-test/target/release/mirabox-test"
PACKAGE_BINARY = PACKAGE / "bin/mirabox-test-linux-x86_64"


def comprobar_plataforma():
    if sys.platform != "linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        raise RuntimeError(
            "Esta versión del controlador Mirabox solo se construye para Linux x86_64."
        )



class BuildPyWithRust(build_py):
    def run(self):
        # Reutiliza el ejecutable incluido en el repositorio.
        # Solo compila si todavía no existe.
        if not PACKAGE_BINARY.is_file():
            comprobar_plataforma()

            if shutil.which("cargo") is None:
                raise RuntimeError(
                    "No se encontró el ejecutable Mirabox ni Cargo para compilarlo."
                )

            if not CARGO_MANIFEST.is_file():
                raise RuntimeError(
                    f"No se encontró el manifiesto Rust: {CARGO_MANIFEST}"
                )

            print("\n===== COMPILANDO CONTROLADOR MIRABOX =====\n")

            subprocess.run(
                [
                    "cargo",
                    "build",
                    "--release",
                    "--manifest-path",
                    str(CARGO_MANIFEST),
                ],
                cwd=str(CARGO_MANIFEST.parent),
                check=True,
            )

            if not SOURCE_BINARY.is_file():
                raise RuntimeError(
                    f"No se generó el ejecutable esperado: {SOURCE_BINARY}"
                )

            PACKAGE_BINARY.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SOURCE_BINARY, PACKAGE_BINARY)

        print(f"\nControlador Mirabox incluido: {PACKAGE_BINARY}\n")

        super().run()
       
class LinuxX8664Wheel(bdist_wheel):
    def finalize_options(self):
        super().finalize_options()
        comprobar_plataforma()
        self.root_is_pure = False

    def get_tag(self):
        _, _, platform_tag = super().get_tag()
        return "py3", "none", platform_tag


setup(
    cmdclass={
        "build_py": BuildPyWithRust,
        "bdist_wheel": LinuxX8664Wheel,
    }
)
