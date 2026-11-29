FiercyLauncher — TLS hotfix (29.11.2026)

Причина
-------
Однофайловый FiercySetup.exe запускает установленный FiercyLauncher и передаёт
ему своё окружение Windows. Переменная REQUESTS_CA_BUNDLE могла ссылаться на
%TEMP%\\_MEI...\\certifi\\cacert.pem установщика. После закрытия Setup этот
временный каталог удаляется, и обращения к GitHub / Modrinth / API падают с:
"Could not find a suitable TLS CA certificate bundle, invalid path".

Что изменено
------------
- tls_bootstrap.py распознаёт CA-путь из чужого PyInstaller _MEI-каталога как
  временный и заменяет его на certifi\\cacert.pem текущей установки.
- Собственный _MEI-каталог активного one-file процесса и действительный
  пользовательский CA-файл вне _MEI сохраняются.
- TLS verification не отключается.
- Добавлены тесты для передачи окружения от Setup к onedir приложению.

Установка в исходный проект
---------------------------
Распакуй архив поверх проекта FiercyLauncher с заменой файлов.
Затем пересобери Windows-пакет штатным build_windows.bat / workflow в своём
окружении. Самостоятельно опубликованный GitHub Release этот архив не меняет.

Дополнительная защита установщика
--------------------------------
FiercySetup теперь передаёт дочернему FiercyLauncher постоянный сертификат из
установленной папки `_internal/certifi/cacert.pem`, а не собственный временный
сертификат из каталога `_MEI...`.
