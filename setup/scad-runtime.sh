#!/usr/bin/env bash
# Optional Ubuntu 24.04 amd64 / WSL2 compiler. No system installs or postinst scripts.
set -euo pipefail
cd -P "$(dirname "$0")/.."
exec /usr/bin/python3 -I - "$@" <<'PY'
import hashlib
import os
import platform
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote

# Ubuntu noble release pocket. Pin the entire ELF closure and Liberation fonts.
archives = """
065c2ab1abc9108b17d401016dc594b79750904390f095845c93bb06e1153acc  fonts-liberation_1%3a2.1.5-3_all.deb
2eb8b748f61e86ba8580fec4a26e8acdcbf526539a666e8a22d037553118198d  lib3mf1t64_1.8.1+ds-4.1build2_amd64.deb
2adee8d676a430ca2435461b5d536140f70dbf4268d8bb7bd21db15d4deb51b2  libapparmor1_4.0.0-beta3-0ubuntu3_amd64.deb
f8483917fd216e248143eba1c80dfc9384b94fb4dac402194a98c11505674269  libasyncns0_0.8-6build4_amd64.deb
d36329139070037ce08aad7f12ecbf6ad14ae764b5dd824915fdc7e319205369  libboost-filesystem1.83.0_1.83.0-2.1ubuntu3_amd64.deb
a72f5c27dc06d7cc5fffbbd818d71dec4316871adb1815394d716fd17c150088  libboost-program-options1.83.0_1.83.0-2.1ubuntu3_amd64.deb
74492419b8fda803774b8c9acef6afc5d2f9ff31782635aae212906adae7b277  libbrotli1_1.1.0-2build2_amd64.deb
8e97b7d541416512a81e7845c5f21910344c9c5c610893cf265d3298e0caad6b  libbsd0_0.12.1-1build1_amd64.deb
695132af8a40fe417f7d4e5ea742d64521c04e069442a4719c2bd0f10ab93d94  libbz2-1.0_1.0.8-5.1_amd64.deb
af36c7ac770770fe3d3c10e85d6bc538e76e57570ba7db7d397fb9f654783ef3  libc6_2.39-0ubuntu8_amd64.deb
96950b306889ff6e4248bb937b0a3b56e72dacf643fe732214ce375f0f6bbb36  libcairo2_1.18.0-3build1_amd64.deb
a6cce0b5f149707a6359e4f03a05fb7417c5e1d3fde9e12c651e804b4c479bbb  libcap2_1%3a2.66-5ubuntu2_amd64.deb
c95d59cad331f88ddffa3a85f1119bac98dd956916af642c60dd66a485ee97df  libcom-err2_1.47.0-2.4~exp1ubuntu4_amd64.deb
bbb55111182a44d0fe97a84120407e17bb6e23d41e2670d73aa78f619e29efa2  libdbus-1-3_1.14.10-4ubuntu4_amd64.deb
856f534738da20fa9d8c271e17781fba3dc180bbbab116c22a0b569f6f506e25  libdouble-conversion3_3.3.0-1build1_amd64.deb
730b29497212289cda8a3139e693a3538af0cb57846c24f807d1bb293a591c5e  libexpat1_2.6.1-2build1_amd64.deb
f2396692573407b2fbc92cd83148342d4aec717d42d5e24ac64c471204a0b7a9  libflac12t64_1.4.3+ds-2.1ubuntu2_amd64.deb
a2bc05cfef021fdb84285036f98eda5ebec3c4b7a378f5aa2bdba5c4d3d8d586  libfontconfig1_2.15.0-1.1ubuntu2_amd64.deb
321dda934f62fa8af08529a8c4c34b0ec040f172c0a945dce10b8be6f1014917  libfreetype6_2.13.2+dfsg-1build3_amd64.deb
a39efdcaa2245f026dc3254ce14fcff255fc430a17064632b6ba7c5da974a912  libgcc-s1_14-20240412-0ubuntu1_amd64.deb
ff32bae487706ba6ca646b5b72d89b935e3b8b2811d02e4ad7360cb97d90e2d0  libgcrypt20_1.10.3-2build1_amd64.deb
e2b2fadeb883f073b566ad1d7874f6702397514d258473e96152a89d4d502a09  libgl1_1.7.0-1build1_amd64.deb
ffef730aac883b1cb1641eae6149da4091a890330d786916f29ea10de362ba9e  libglew2.2_2.2.0-4build1_amd64.deb
629359e915f4466cf9cb0fa6c38270d9af1e03e28fab557ce31977d5ab34f13d  libglib2.0-0t64_2.80.0-6ubuntu1_amd64.deb
4288833eebfbf6b00d1ae98159f429e1f7f6398288c9305edeeb185d9ed048d9  libglu1-mesa_9.0.2-1.1build1_amd64.deb
33f5e07c74f73c2bfb44086ae0f9e6da52acd6c104d30ffe8fd768d8253d5e82  libglvnd0_1.7.0-1build1_amd64.deb
aa4953182f30abde90cb5b072e83d7286b557b325769b8686196a7bd396d8795  libglx0_1.7.0-1build1_amd64.deb
649a5ee5f74f0aa1e1b9c4f169eabbae56a79aa5aac51ef733eb9e18700bd8fc  libgmp10_2%3a6.3.0+dfsg-2ubuntu6_amd64.deb
81a30b5888e0af43b72bfdbdb44209b82e521eadf8848ff201542e6d258f6a1f  libgpg-error0_1.47-3build2_amd64.deb
e2a91c59a2b26649ed0b331bedab0c92e56cc2021cce27df1080089edaad7aba  libgraphite2-3_1.3.14-2build1_amd64.deb
0e22fb29a907ef6deeb56543bcbf9f736500cb37da2e3a6257c1bedf7c0783db  libgssapi-krb5-2_1.20.1-6ubuntu2_amd64.deb
d6f7eea2244f98aa0463a056680d4629476bf624767ede301560e24add686b5c  libharfbuzz0b_8.3.0-2build2_amd64.deb
d29c97a21a3e3254731cfac186e4d4e611e5e67d2c9a0430f6acfbd9acaefa2e  libicu74_74.2-1ubuntu3_amd64.deb
212318ab9c98e151cfd331b9310827d43316dcf33e1e0e8d3d9fc2b3fbd88cfb  libk5crypto3_1.20.1-6ubuntu2_amd64.deb
0679f198b0128179e46cdf956fb2022c23c758664c00bc8efa0382d509683a8a  libkeyutils1_1.6.3-3build1_amd64.deb
10ab284396a94349aa319c7c0a59cc747c5d75ba8b81e0ffcbdae96d8d8a2a78  libkrb5-3_1.20.1-6ubuntu2_amd64.deb
5a6aa4d7f11ccad8f4bdfbce5e718827875d9440b1fb3d40c82dff0d9edb6e9b  libkrb5support0_1.20.1-6ubuntu2_amd64.deb
b9b69dedb126755f063396a6d3a3361066f9661f1c21cf5635cdd5ff6605796a  liblz4-1_1.9.4-1build1_amd64.deb
28851b3997e4ba74bb3197bd58796bd3041c204c21df85fe0ddafdcaced647f0  liblzma5_5.6.1+really5.4.5-1_amd64.deb
77f8cdbf03a43656bbf6604e18bd16834fc8bf2c949d4fbdf24ac297869b667a  libmd0_1.1.0-2build1_amd64.deb
34fd2e7a7aa62ada2597cffd4529f086cb5058a6d7ac0048695254bd9fd882d7  libmd4c0_0.4.8-1build1_amd64.deb
d739e9a3565f98b8b72a9e203a9a537bd1090af6cafb94c98adf8e27f9d3fb94  libmp3lame0_3.100-6build1_amd64.deb
a25c2f5f123829ab144f31ddb22f4363b7206eb21bf821bfbecca5753ccfc6be  libmpfr6_4.2.1-1build1_amd64.deb
5c297ac68cecdab93a7bcf694d769e553234999c446e019257d7df0d4be4bbc2  libmpg123-0t64_1.32.5-1ubuntu1_amd64.deb
fbdb2fedbafb02c3f07f2c2ddeb4018b5e94e13462f93fbececdcefc06fe2ac1  libogg0_1.3.5-3build1_amd64.deb
05cb5402e0de2d56e56ab9b87ab580cb9201a3a24ba91fbdebb6a8c05be733ca  libopencsg1_1.5.0-1build2_amd64.deb
da36bd4d30c13b40b697fa8b72cc09d309ff36a5bd9750341ef78492bf3f3966  libopengl0_1.7.0-1build1_amd64.deb
6d8da32a832e655c9603543b47a0bc90c6f60bdee0c00fe7499bd50acad566cf  libopus0_1.4-1build1_amd64.deb
ba3608a572b918e40668cf81efc223eeaca41b5a54db9c2932937f3b6c3ab614  libpcre2-16-0_10.42-4ubuntu2_amd64.deb
bb38c38adb4ef548f2851b5cf7f70bbdbcb27d582c17550aa053edb9e4098d84  libpcre2-8-0_10.42-4ubuntu2_amd64.deb
d9c2931c4c424615eeab9dd5ae08bfc608b84e803c1d3ccddf319270db213421  libpixman-1-0_0.42.2-1build1_amd64.deb
128d505038cc19dfc218658562ca5917ec242b79e6e2bbfb65ee27f297a53924  libpng16-16t64_1.6.43-5build1_amd64.deb
9f19b90d61a4a2e46a422382e4ea1d6a1083bbb2afeac896ea00b7d309a240cf  libpulse0_1%3a16.1+dfsg1-2ubuntu10_amd64.deb
9ef9062b203e23c05c666a69fea484d16007fb19949965f513e586f792dbd41f  libqscintilla2-qt5-15_2.14.1+dfsg-1build3_amd64.deb
8fb5c6a51ae436fefc41e0c9ad7a363ba8ab6b35db727eff5a469de2ee9f52bc  libqt5core5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
c40a1469d41339bb8888f35d7dc6327d4bdd634b69974eaaaabe1b03f8924344  libqt5dbus5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
7ea731b02f9bc68864f7bdca8d76a39ed2b2919501bf711f727ae625e08a58b1  libqt5gamepad5_5.15.13-1_amd64.deb
e2c8a969c3566bdad2b692c611ec0e6bbeaeed88db55e71bbd4f61a414b89252  libqt5gui5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
cb22a460fbc861fdd1177f2f25037b5cb9fa6c345bfc3e429fed962047a098ce  libqt5multimedia5_5.15.13-1_amd64.deb
1b331252a34b1eb66e6deb8012d45db993fe3eb27ac6ded4978c7886471659d6  libqt5network5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
7576b79215515f2a126da74d5542ed7769974d8e96069c7fd68a4f44e56b538e  libqt5printsupport5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
bdcb4395194d5062fcbda9ba70ae6d4deef75671d70140543d58ef34728dff53  libqt5widgets5t64_5.15.13+dfsg-1ubuntu1_amd64.deb
d1c0111d685548ed0ea7d30eca963ef3fcccaad2083843d5bcc9a42e7bf79c49  libsndfile1_1.2.2-1ubuntu5_amd64.deb
3b296b6acb240c623e182f42d42ff48b936eaadec415a312051e80d74d6f5492  libspnav0_1.1-2_amd64.deb
6cde53feabd28f26586a4db2ffb9fc84e7b0598aee15b33bee907b6392a92d24  libssl3t64_3.0.13-0ubuntu3_amd64.deb
4863e880d6ee538e4734c430c5579c1ac933b88a42c25bc9980d0f148c54b21e  libstdc++6_14-20240412-0ubuntu1_amd64.deb
64ba97fddff491b86597e93b078e2fe3256cb80f9a113ae9d8dd1361f01b84ed  libsystemd0_255.4-1ubuntu8_amd64.deb
4ba2c3a10469d1ab8e01a9af8e39093ed43addada658c04737287c5f91a1645b  libuuid1_2.39.3-9ubuntu6_amd64.deb
d704ac0a5dd7a9797a2f2dc86fc8333c9973023b98b3510dcd2f1cc00da3624d  libvorbis0a_1.3.7-1build3_amd64.deb
866c561fe81d4430a48c820f4e62f3cd138f4c8c7664f9203f02c1ced2eb55d4  libvorbisenc2_1.3.7-1build3_amd64.deb
397f84347476a3c5786b39f3ff6f0f82866eb3d8be6d2ad3efeadf019efe5b80  libx11-6_2%3a1.8.7-1build1_amd64.deb
7d0d357e47cd6e1042be34da1d37cea313420b000035e71e855087c8268ab127  libx11-xcb1_2%3a1.8.7-1build1_amd64.deb
e40d29f1d1a62393bacaedebe0da3d9006084152a9f7e5e029293f08ce1c5c80  libxau6_1%3a1.0.9-1build6_amd64.deb
7d83a0668b1a693b5ea2e496206e8371fb6beda4c54a2b4b3902005915c272c5  libxcb-render0_1.15-1ubuntu2_amd64.deb
229d1280d459f1ba44c22939d3f9b61d9d20932d9a646b3fe4ce50be4cdf2325  libxcb-shm0_1.15-1ubuntu2_amd64.deb
e1c6611d11ad7398326f1bf028afc34c3b14c51d917a3426b966ed4b9687fa58  libxcb1_1.15-1ubuntu2_amd64.deb
bcd336fce11ce2a45f34d0f95e6980af22529f22147e8f98c156e5cee8ee42bb  libxdmcp6_1%3a1.1.3-0ubuntu6_amd64.deb
45783969a9ece9d7b7b733b8c60981584c53c6bc5ee3b42d295d2f80d1285679  libxext6_2%3a1.3.4-1build2_amd64.deb
8c4efd7abe155df3cf0f9b64d659f2d866215785f8e8c44234fbb341d58cc967  libxml2_2.9.14+dfsg-1.3ubuntu3_amd64.deb
d70bd831aebe8d4834b5dd2ed98df26dd6bd27f1042c47543bd7f66df1ae22ea  libxrender1_1%3a0.9.10-1.1build1_amd64.deb
d7484efd8d9968ecab9e488fde59980fc633e0eb2bbf7f1ea8e33bf71c9ff1fb  libzip4t64_1.7.3-1.1ubuntu2_amd64.deb
4dcc3ba9606a5837a55248d08162a5b426dd621f75c0eb24d86409e0d0e71d52  libzstd1_1.5.5+dfsg2-2build1_amd64.deb
25341fb76f9c1f01619d1770cef18002d1502d6c9db11912ec6eaaf258b04a22  openscad_2021.01-6build4_amd64.deb
0b93d16d7498f092fa3070fbbad28cdbc6b3d640f1a7681b96fc37f20d1219f1  zlib1g_1%3a1.3.dfsg-3.1ubuntu2_amd64.deb
"""
libraries = """
lib3MF.so.1 libFLAC.so.12 libGL.so.1 libGLEW.so.2.2 libGLU.so.1 libGLX.so.0
libGLdispatch.so.0 libOpenGL.so.0 libQt5Core.so.5 libQt5DBus.so.5 libQt5Gamepad.so.5
libQt5Gui.so.5 libQt5Multimedia.so.5 libQt5Network.so.5 libQt5PrintSupport.so.5
libQt5Widgets.so.5 libX11-xcb.so.1 libX11.so.6 libXau.so.6 libXdmcp.so.6 libXext.so.6
libXrender.so.1 libapparmor.so.1 libasyncns.so.0 libboost_filesystem.so.1.83.0
libboost_program_options.so.1.83.0 libbrotlicommon.so.1 libbrotlidec.so.1 libbsd.so.0
libbz2.so.1.0 libc.so.6 libcairo.so.2 libcap.so.2 libcom_err.so.2 libcrypto.so.3
libdbus-1.so.3 libdouble-conversion.so.3 libexpat.so.1 libfontconfig.so.1
libfreetype.so.6 libgcc_s.so.1 libgcrypt.so.20 libglib-2.0.so.0 libgmp.so.10
libgpg-error.so.0 libgraphite2.so.3 libgssapi_krb5.so.2 libharfbuzz.so.0
libicudata.so.74 libicui18n.so.74 libicuuc.so.74 libk5crypto.so.3 libkeyutils.so.1
libkrb5.so.3 libkrb5support.so.0 liblz4.so.1 liblzma.so.5 libm.so.6 libmd.so.0
libmd4c.so.0 libmp3lame.so.0 libmpfr.so.6 libmpg123.so.0 libogg.so.0 libopencsg.so.1
libopus.so.0 libpcre2-16.so.0 libpcre2-8.so.0 libpixman-1.so.0 libpng16.so.16
libpulse.so.0 libpulsecommon-16.1.so libqscintilla2_qt5.so.15 libresolv.so.2
libsndfile.so.1 libspnav.so.0 libstdc++.so.6 libsystemd.so.0 libuuid.so.1
libvorbis.so.0 libvorbisenc.so.2 libxcb-render.so.0 libxcb-shm.so.0 libxcb.so.1
libxml2.so.2 libz.so.1 libzip.so.4 libzstd.so.1 ld-linux-x86-64.so.2
""".split()


def check_path(path):
    if path.is_symlink() or path.resolve() != path:
        raise SystemExit("Choose a local cache without linked paths.")


def check_packages(cache, offline):
    packages = cache / "packages"
    check_path(packages)
    packages.mkdir(exist_ok=True)
    pins = {name: digest for digest, name in map(str.split, archives.strip().splitlines())}
    needed = []
    for name in pins:
        path = packages / name
        check_path(path)
        if not path.exists():
            pkg, version, _ = unquote(name).split("_")
            needed.append(f"{pkg}={version}")
    if needed:
        if offline:
            raise SystemExit("Missing packages. Run setup online once.")
        subprocess.run(["/usr/bin/apt-get", "download", *needed], cwd=packages, check=True)
    for name, expected in pins.items():
        path = packages / name
        check_path(path)
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise SystemExit(f"Package did not match the reviewed digest, {name}.")
        yield path


def assemble(cache, verify, offline):
    with TemporaryDirectory(dir=cache) as tmp:
        unpacked = Path(tmp) / "extracted"
        for deb in check_packages(cache, offline):
            subprocess.run(["/usr/bin/dpkg-deb", "-x", deb, unpacked], check=True)
        runtime = Path(tmp) / "runtime"
        (runtime / "lib").mkdir(parents=True)
        (runtime / "fonts").mkdir()
        for name in libraries:
            candidates = list((unpacked / "usr/lib").rglob(name))
            if len(candidates) != 1 or not candidates[0].resolve().is_relative_to(unpacked):
                raise SystemExit(f"Unexpected library source, {name}.")
            shutil.copy(candidates[0], runtime / "lib" / name)
        shutil.copy(unpacked / "usr/bin/openscad", runtime)
        for font in (unpacked / "usr/share/fonts/truetype/liberation").glob("LiberationSans*.ttf"):
            shutil.copy(font, runtime / "fonts")
        (runtime / "fonts.conf").write_text(
            "<fontconfig><dir>/runtime/fonts</dir><cachedir>/tmp/cache</cachedir></fontconfig>"
        )
        verify(runtime)
        runtime.rename(cache / "runtime")


def main():
    if sys.argv[1:] not in ([], ["--offline"]):
        raise SystemExit("Usage: bash setup/scad-runtime.sh [--offline]")
    os.umask(0o077)
    os_info = platform.freedesktop_os_release()
    if (os_info["ID"], os_info["VERSION_ID"], platform.machine()) != ("ubuntu", "24.04", "x86_64"):
        raise SystemExit("Use Ubuntu 24.04 amd64, including the default WSL2 distribution.")
    if os.geteuid() == 0:
        raise SystemExit("Run as the desktop user without sudo.")
    for tool in ("bwrap", "prlimit", "dpkg-deb", "apt-get"):
        if not os.access("/usr/bin/" + tool, os.X_OK):
            raise SystemExit(f"Missing {tool}. See docs/scad-runtime.md.")
    worker = runpy.run_path("workshop/app/scad_runtime.py")
    cache = Path.home() / ".cache/cad-workshop/openscad-2021.01-amd64"
    check_path(cache)
    cache.mkdir(exist_ok=True, parents=True)
    if (cache / "runtime").exists():
        worker["_verify"](cache / "runtime")
    else:
        assemble(cache, worker["_verify"], "--offline" in sys.argv)
    if not worker["status"]()["ready"]:
        raise SystemExit("OpenSCAD isolation check failed. Review docs/scad-runtime.md.")
    fixture = (
        b'part="label"; if(part=="label") linear_extrude(2) '
        b'text("CAD", font="Liberation Sans:style=Bold"); else cube(5);'
    )
    parts = worker["compile_parts"](fixture, ["label", "block"])
    if len(parts["block"]) != 84 + 12 * 50 or len(parts["label"]) <= len(parts["block"]):
        raise SystemExit("OpenSCAD synthetic selector or font test failed.")
    print("Isolated OpenSCAD 2021.01 ready.")


main()
PY
