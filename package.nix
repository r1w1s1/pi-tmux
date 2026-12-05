{ lib, stdenvNoCC }:

stdenvNoCC.mkDerivation {
  pname = "pi-tmux";
  version = "0-unstable";

  dontUnpack = true;

  installPhase = ''
    runHook preInstall

    install -Dm644 ${./pi-tmux.ts} "$out/share/pi-tmux/pi-tmux.ts"
    install -Dm644 ${./pi-tmux.conf} "$out/share/pi-tmux/pi-tmux.conf"
    install -Dm644 ${./LICENSE} "$out/share/licenses/pi-tmux/LICENSE"

    runHook postInstall
  '';

  meta = {
    description = "Event-driven Pi agent status integration for tmux";
    homepage = "https://github.com/r1w1s1/pi-tmux";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
}
