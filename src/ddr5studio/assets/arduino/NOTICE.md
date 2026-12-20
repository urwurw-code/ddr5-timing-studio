# Сторонний компонент: прошивка Arduino из SPD-Reader-Writer

Файлы `SpdReaderWriter.ino`, `SpdReaderWriterSettings.h` и `LICENSE-GPL-3.0.txt`
взяты из проекта [1a2m3/SPD-Reader-Writer](https://github.com/1a2m3/SPD-Reader-Writer)
(ветка `master`, коммит `53d05bc15cd6d68aef187d083854e75874f13846`).

Copyright (C) 2021-2023 A213M. Лицензия: **GNU GPL v3.0**
(полный текст — в `LICENSE-GPL-3.0.txt`).

Прошивка распространяется как отдельная программа для микроконтроллера Arduino;
DDR5 Timing Studio взаимодействует с ней по последовательному протоколу.
Исходники прошивки доступны в этом каталоге и в GitHub-репозитории
[1a2m3/SPD-Reader-Writer](https://github.com/1a2m3/SPD-Reader-Writer).

Поддерживаемые функции: чтение/запись SPD (DDR5), сканирование I2C, RSWP
(обратимая программная защита от записи), выдача версии прошивки, тест связи.
