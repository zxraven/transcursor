# UTF-8
# Windows PE Version Info embedded into Transcursor.exe so Windows Taskbar Tray Settings
# displays "Transcursor" instead of "Transcursor.exe".
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 0, 0, 0),
    prodvers=(1, 0, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Transcursor'),
            StringStruct('FileDescription', 'Transcursor'),
            StringStruct('FileVersion', '1.0.0.0'),
            StringStruct('InternalName', 'Transcursor'),
            StringStruct('OriginalFilename', 'Transcursor.exe'),
            StringStruct('ProductName', 'Transcursor'),
            StringStruct('ProductVersion', '1.0.0.0'),
          ],
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
