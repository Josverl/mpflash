# mpremoteboard

`mpremoteboard` is the lightweight board and runner API used by MPFlash. It
provides serial-port discovery, raw MicroPython board metadata, `mpremote`
command execution, and the board-side filesystem scripts without importing
MPFlash, its firmware database, or its CLI configuration.

```python
from mpremoteboard import MPRemoteBoard

board = MPRemoteBoard("/dev/ttyACM0")
board.get_mcu_info(soft_reset=False)
print(board.port, board.version, board.board_id)
```

On WSL2, `wait_for_restart()` automatically attempts to reattach a missing
device using `usbipd` when available. Create the board with `usbipd=False` to
disable this behavior. The device must already be shared with usbipd.

The package is in the MPFlash uv workspace and has its own distribution
metadata. MPFlash-specific board matching and legacy behavior are kept in
`mpflash.remote_board`; this distribution is the only `mpremoteboard` package.

`get_mcu_info`, `get_board_info_toml`, and `run_command` accept `soft_reset`.
The deprecated `resume` argument is also supported: `True` or `None` preserves
state and `False` requests a reset. Passing both arguments raises `TypeError`.
Both board classes preserve interpreter state by default, including during
metadata probing. Pass `soft_reset=True` to restore MPFlash's previous
metadata-probing behavior.

When probing a board, a nonempty `[mpflash].board_id` in `board_info.toml`
overrides the firmware-reported board ID. Reading the TOML directly only
updates `board.toml`.

Applications can subclass `MPRemoteBoard` to customize port resolution,
board identity, TOML metadata, restart handling, or retries. Set
`retry_policies` on a subclass to map `get_mcu_info`, `get_board_info_toml`,
`run_command`, or `mip_install` to `(attempts, delay_seconds)` pairs;
unspecified operations run once without a delay. Set
`board.instance_retry_policies` to a dictionary to override the class policies
for one board, or to `None` to use the class policies again.
