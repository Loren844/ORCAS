"""Serveur Modbus TCP d'un bassin."""

from __future__ import annotations

from pymodbus.constants import ExcCodes
from pymodbus.datastore import (
    ModbusDeviceContext,
    ModbusSequentialDataBlock,
    ModbusServerContext,
)
from pymodbus.server import ModbusTcpServer

from .modbus_map import COIL_COUNT, INPUT_REGISTER_COUNT, UNIT_ID, Coil, InputRegister

# Codes fonction utilisés pour accéder au datastore.
_FC_READ_COILS = 1
_FC_READ_INPUT_REGISTERS = 4


class _DeviceContext(ModbusDeviceContext):
    """Registres d'un bassin dont certains capteurs peuvent être muets (INC-03)."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.muted: set[int] = set()

    async def async_getValues(self, func_code: int, address: int, count: int = 1):
        if func_code == _FC_READ_INPUT_REGISTERS and any(
            address <= a < address + count for a in self.muted
        ):
            # La passerelle ne reçoit pas de réponse de la sonde : exception Modbus 0x0B.
            return ExcCodes.GATEWAY_NO_RESPONSE
        return await super().async_getValues(func_code, address, count)


class TankRegisters:
    """Les registres Modbus d'un bassin, vus du simulateur.

    Le simulateur écrit les *input registers* (capteurs) et lit les *coils* (actionneurs) ;
    le contrôleur de bassin fait l'inverse à travers le réseau.
    """

    def __init__(self) -> None:
        # Le datastore décale les adresses de 1 : un bloc commençant à 1 expose l'adresse 0.
        self.device = _DeviceContext(
            di=ModbusSequentialDataBlock(1, [False] * COIL_COUNT),
            co=ModbusSequentialDataBlock(1, [False] * COIL_COUNT),
            hr=ModbusSequentialDataBlock(1, [0] * INPUT_REGISTER_COUNT),
            ir=ModbusSequentialDataBlock(1, [0] * INPUT_REGISTER_COUNT),
        )
        self.context = ModbusServerContext(devices={UNIT_ID: self.device}, single=False)

    def set_input(self, register: InputRegister, raw: int) -> None:
        self.device.setValues(_FC_READ_INPUT_REGISTERS, int(register), [raw])

    def get_input(self, register: InputRegister) -> int:
        return self.device.getValues(_FC_READ_INPUT_REGISTERS, int(register), 1)[0]

    def mute(self, register: InputRegister, muted: bool = True) -> None:
        """Sonde muette : toute lecture de ce registre répond par une exception Modbus."""
        if muted:
            self.device.muted.add(int(register))
        else:
            self.device.muted.discard(int(register))

    def get_coil(self, coil: Coil) -> bool:
        return bool(self.device.getValues(_FC_READ_COILS, int(coil), 1)[0])

    def set_coil(self, coil: Coil, value: bool) -> None:
        self.device.setValues(_FC_READ_COILS, int(coil), [value])


def create_server(registers: TankRegisters, host: str, port: int) -> ModbusTcpServer:
    """Serveur Modbus TCP qui expose les registres d'un bassin."""
    return ModbusTcpServer(registers.context, address=(host, port))
