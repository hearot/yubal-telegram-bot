{
  lib,
  python3Packages,
}:

let
  inherit (lib.importTOML ../pyproject.toml) project;
in
python3Packages.buildPythonApplication {
  pname = project.name;
  inherit (project) version;
  pyproject = true;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../LICENSE
      ../README.md
      ../pyproject.toml
      (lib.fileset.fileFilter (file: file.hasExt "py") ../tests)
      (lib.fileset.fileFilter (file: file.hasExt "py") ../yubal_telegram_bot)
      ../yubal_telegram_bot/logo.jpg
      ../yubal_telegram_bot/logo-sec.jpg
    ];
  };

  build-system = [ python3Packages.setuptools ];

  dependencies = [
    python3Packages.httpx
    python3Packages.python-telegram-bot
  ];

  nativeCheckInputs = [ python3Packages.pytestCheckHook ];

  meta = {
    inherit (project) description;
    homepage = project.urls.Repository;
    license = lib.licenses.mit;
    mainProgram = "yubal-telegram-bot";
  };
}
