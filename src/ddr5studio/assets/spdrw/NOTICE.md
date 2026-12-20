# SPD-Reader-Writer — сторонний аппаратный бэкенд

Файлы `spdrwcore.dll`, `CPUIDAPI.dll` взяты из официального релиза
[1a2m3/SPD-Reader-Writer 20231210](https://github.com/1a2m3/SPD-Reader-Writer/releases/tag/20231210)
(версия 2.23.12.10). Автор: A213M / 1a2m3. Лицензия: **GNU GPL v3.0**
(`LICENSE-GPL-3.0.txt` в этом каталоге).

`SpdRwBridge.exe` — небольшая программа-обёртка (x86, .NET Framework 4.x),
скомпилированная из `tools/upstream/SpdRwBridge.cs` в этом же репозитории.
Она вызывает публичные методы `spdrwcore.dll` и печатает результат строками
`TOKEN value`. Исходный код обёртки и оригинального SPD-Reader-Writer открыт.

Зачем: аппаратные операции (COM-порт Arduino, RSWP и др.) выполняются
проверенным кодом самого SPD-Reader-Writer, а DDR5 Timing Studio предоставляет
русскоязычный интерфейс, резервные копии и проверку записанных данных.

Исходники оригинального проекта: https://github.com/1a2m3/SPD-Reader-Writer

