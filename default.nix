{ pkgs ? import <nixpkgs> {} }:
let
  python = pkgs.python3.withPackages (p: [ p.cryptography ]);
in
pkgs.runCommand "noctalia-ugreen-plugin" {} ''
  mkdir -p "$out"
  cp -r ${./ugreen}/. "$out/"
  chmod u+w "$out/client.luau"
  substituteInPlace "$out/client.luau" --replace-fail '"python3"' '"${python}/bin/python3"'
''
