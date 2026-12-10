{
  description = "Inventory Management (Vue 3 + FastAPI) development environment";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs =
    { nixpkgs, ... }:
    let
      systems = [
        "aarch64-darwin"
        "aarch64-linux"
        "x86_64-linux"
        "x86_64-darwin"
      ];
      forEachSystem = nixpkgs.lib.genAttrs systems;
    in
    {
      formatter = forEachSystem (system: nixpkgs.legacyPackages.${system}.nixfmt);

      devShells = forEachSystem (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          shell = pkgs.mkShell {
            name = "inventory-management";
            packages = with pkgs; [
              # backend (server/)
              python312
              uv
              # frontend (client/)
              nodejs_22
              # tooling
              git
              gh
              curl
              jq
              lsof
            ];

            UV_PYTHON = "${pkgs.python312}/bin/python3.12";
            UV_PYTHON_DOWNLOADS = "never";
            UV_PROJECT_ENVIRONMENT = ".venv";
            PYTHONNOUSERSITE = "1";

            # Binary Python wheels may depend on these libraries on Linux.
            shellHook =
              pkgs.lib.optionalString pkgs.stdenv.hostPlatform.isLinux ''
                export LD_LIBRARY_PATH="${
                  pkgs.lib.makeLibraryPath [
                    pkgs.stdenv.cc.cc.lib
                    pkgs.zlib
                  ]
                }''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
              ''
              + ''
                echo "Inventory Management: Python 3.12 + uv, Node 22."
                echo "  backend : (cd server && uv sync && uv run python main.py)  # :8001"
                echo "  frontend: (cd client && npm install && npm run dev)"
              '';
          };
        in
        {
          default = shell;
          dev = shell;
        }
      );
    };
}
