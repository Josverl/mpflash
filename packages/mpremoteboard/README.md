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

The package is in the MPFlash uv workspace and has its own distribution
metadata. MPFlash-specific board matching and legacy behavior are kept in
`mpflash.remote_board`; this distribution is the only `mpremoteboard` package.

Applications can subclass `MPRemoteBoard` to customize port resolution,
board identity, TOML metadata, restart handling, or retries. Set
`retry_policies` to map `get_mcu_info`, `get_board_info_toml`, `run_command`,
or `mip_install` to `(attempts, delay_seconds)` pairs; unspecified operations
run once without a delay.
