# SD cards over SPI

A card is a removable disk shared by firmware and the **SD Card** widget. Both
use the same image. Firmware can store raw sectors, implement a custom format,
or use a filesystem. **Files** understands FAT16 and FAT32. **Raw sectors**
works even on a blank, damaged or unknown filesystem.

If updating an older checkout, close the app and rebuild both native modules
with `.venv/bin/python -m pip install -e '.[gui]'` from the repository root.
The desktop FAT tools use the bundled FatFs library. No system mount or
administrator privileges are needed.

## Try raw storage

Open **File → Examples → SD Card (SPI) → Raw sectors · Pico 2 C** in this
checkout, or run the following command from the repository root.

```sh
.venv/bin/rp2040-sim gui --project examples/sdcard-raw-c.json
```

1. Leave the example card blank and inserted. The demo overwrites sector 100.
2. Press **F7** to build with [ARM GCC](getting-started.md#build-your-own-c-code).
   Select **Normal mode** and press **F5**. The firmware writes a sector, reads
   it back and pauses at a breakpoint.
3. Open **Runner → Layout → SD storage**. Select **Raw sectors**, type `100` in
   the sector box and press Enter. Expect `00` through `FF` repeated twice.
   **Byte offset** with `0xC800` shows the same sector. **Activity** shows the
   write and read. The unformatted message on **Files** is expected.
4. Press **Ctrl+S** and select a new project folder to keep the image.

![Pico 2 after reading back sector 100 in the SD storage layout](images/sd-card.png)

## Add a card to another project

Pause, go to **Circuit**, add **SD Card (SPI)** and connect the four ports.
These are the pins used by the examples and an alternative tested on SPI1.

| Card port | SPI0 | SPI1 | Firmware setup |
| --- | --- | --- | --- |
| MOSI | GP19 | GP11 | SPI TX |
| MISO | GP16 | GP8 | SPI RX |
| SCK | GP18 | GP10 | SPI clock |
| CS | GP17 | GP9 | SIO output, high when inactive |

Multiple cards can share MOSI, MISO and SCK. Give each card its own CS pin
and drive only one low at a time. Select the component, choose **Card size**,
**Insert on open** and **Write protect on open**, then click **Update component**
and **Apply circuit + Reset**. Set the capacity before the first save or write.

| Capacity in MiB | Profile | SPI command address | Desktop format choices |
| --- | --- | --- | --- |
| 16, 32 | SDSC | Byte address | FAT16 |
| 128 (default), 512, 1024 | SDSC | Byte address | FAT16 or FAT32 |
| 4096 | SDHC | Sector number | FAT32 |

Use **Inspect SD card in Runner** or **Runner → Add widget → SD Card**. Duplicate
the widget to monitor different cards, folders or sectors alongside the CPU,
memory or bus inspector. Each widget remembers its card, tab and sector in
the dashboard layout. Insertion and write protection are shared across widgets.

## Format the card and exchange files

1. Close files and unmount the volume in firmware, or stop at a point where all
   writes have finished. Pause the CPU and click **Eject**. A pause alone does
   not flush a firmware filesystem cache. Ejection discards a partial transfer.
2. For a blank card, open **Files → Format…** and choose a filesystem. **Formatting
   replaces the whole image**, including any partition table. Back it up first
   with **Card → Export disk image…** if you need to keep data.
3. Use **New** to create a UTF-8 file or **Upload** to copy a file from your
   computer. **More** offers folder creation, rename, text editing and deletion.
   Folders must be empty to delete them. **Open** enters a folder or previews
   the first 8 KiB as text and hex. Use **Download** for complete files and an
   external editor for binary files or text larger than 8 KiB.
4. Click **Insert**, then initialize the card and mount it again in firmware.
   For the examples, reset and run or build and run. **Card → Write protect**
   can be changed while ejected and blocks firmware writes and desktop edits.

Reading, previewing, downloading and exporting are available while inserted.
The view refreshes as sectors change. A directory can temporarily look incomplete
while the program is writing. Desktop changes to files, sectors and images
require ejection. The separate **Pico files** widget accesses the MicroPython
flash filesystem.

### Raw sectors, activity and details

- **Raw sectors** accepts decimal and `0x` hexadecimal input. Byte offsets select
  the containing 512-byte sector. The left column gives offsets within that
  sector. Amber rows changed since the last read. Use **−** and **+** to move
  one sector. **Edit hex…** requires exactly 512 bytes. **Fill…** repeats one
  byte. **Import…** and **Export…** transfer one 512-byte file. A raw write can
  corrupt a FAT volume just as a firmware sector write can.
- **Activity** shows up to 256 recent events with simulated times, commands,
  sectors and results. Filter by a command such as `CMD24`, a number or text.
  Use **Bus inspector** for individual SPI bytes.
- **Details** shows the image path, card state, capacity, CID, CSD, OCR,
  transferred blocks and bytes, erases and errors.

## Image storage and recovery

New cards start as temporary, zero-filled sparse files. Saving the project
stores each card in `storage/<component-id>.img` beside `circuit.json`.
After that, completed writes update the image directly. A reset keeps the
data, insertion state and write protection. Reopening uses the switches set
in Circuit. **Save project as…** copies media to the new folder. Removing a
component leaves its saved image on disk. Keep the `storage` directory when
moving or backing up a project.

To use an existing disk, choose a matching capacity, eject and select **Card →
Import disk image…**. PicoWorkbench copies the contents into its own image
and leaves the selected file untouched. Export a whole image through the same
menu. Images are uncompressed, exact-capacity binary files with 512-byte
sectors. The FAT tools handle a volume at sector zero or a compatible volume
in an MBR partition. A missing or resized project image produces an error.
Restore the original file before reopening.

Use one running instance per image. Avoid changing a backing file externally
while the project is open. Host file edits stage a working copy, so a full
card may require an additional card's worth of free space. For input replay,
keep a copy of the starting image. Reset after host changes before recording,
and restore the same starting bytes and switches before replaying.

## Firmware examples

The source checkout provides these projects in **File → Examples → SD Card (SPI)**.
The SDK examples use [Pico SDK 2.2.0](sdk-projects.md). **F7** builds C and
**F5** runs it. For the MicroPython example, prepare the [B2 ROM](boot.md#prepare-the-rom-once)
and use **F7 / Run Python** in Normal mode.

| Project | Start with | Expected result |
| --- | --- | --- |
| [Raw C](../examples/sdcard-raw-c.json) | Blank scratch card | [Direct-load C](../firmware/sdcard/raw.c) verifies sector 100 on Pico 2 |
| [FatFs C](../examples/sdcard-fat-c.json) | FAT16 or FAT32, optionally create `host.txt` | [sd_fat](../firmware/sdcard/sd_fat.c) prints the start of `host.txt`, writes `hello.txt` and reports `FatFs result 0` |
| [ADC logger](../examples/sdcard-datalogger.json) | FAT16 or FAT32 | [sd_logger](../firmware/sdcard/sd_logger.c) appends ten ADC0 samples to `sensor.csv`. Move the ADC0 slider while it runs |
| [Custom filesystem](../examples/sdcard-custom-filesystem.json) | Blank scratch card | [sd_custom](../firmware/sdcard/sd_custom.c) creates a one-entry directory with signature `PWB1` at sector 0 and data at sector 1. Reset and run to read it |
| [MicroPython](../examples/sdcard-micropython.json) | FAT16 or FAT32 | [mount.py](../firmware/sdcard/mount.py) mounts `/sd`, writes and reads `python.txt`, then unmounts |

Firmware can also format a scratch card. Set `FORMAT_CARD` to `1` in
`sd_fat.c` for `f_mkfs`, or set `FORMAT = True` in `mount.py` for
`os.VfsFat.mkfs`. **Turn it back off after the first run** to avoid erasing
the card on each subsequent run.

## Protocol and verification

The simulated Pico and Pico 2 Arm targets support SPI0/1 byte transfers with
CPU or DMA. Use 8-bit SPI mode 0 and send at least ten `0xFF` bytes with CS
high before initialization. The examples use CMD0, CMD8, CMD55/ACMD41 and
CMD58, then determine address scaling from OCR. See the [SDK disk driver](../firmware/sdcard/disk.c)
for the full sequence.

The model includes CMD9/10 registers, CMD12/13 stop and status, CMD16 for
512-byte blocks, CMD17/18 reads, CMD24/25 writes, ACMD23, CMD32/33/38 erase
to `0xFF` and CMD59 CRC control. It uses functional busy responses and checks
CRC for CMD0/CMD8 and when enabled. It does not model native SDIO, electrical
or clock waveforms, physical wear or precise card latency. The desktop file
browser has no exFAT support.

Run the focused checks from the repository root with the GUI and dev extras
installed. Real firmware tests use ARM GCC, the matching ROMs and a local
Pico SDK. They skip unavailable prerequisites. The optional `fsck.fat` check
verifies desktop-written volumes independently.

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
    tests/test_sdcard.py tests/test_sd_gui.py tests/test_sd_firmware.py tests/test_dma.py
```
