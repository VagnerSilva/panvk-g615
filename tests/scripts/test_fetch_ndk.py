import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/fetch-ndk.sh"
VERSION = "31.0.16996043"


class FetchNdkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.work = self.root / "work"
        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        self.env.update(
            TEST_NDK_RELEASE="r31-beta1", TEST_NDK_REVISION=f"{VERSION}-beta1",
            TEST_NDK_PREBUILT="linux-x86_64", DOWNLOAD_LOG=str(self.root / "download.log"),
        )
        self.set_host("Linux", "x86_64")
        self.tool("curl", 'printf "%s\\n" "$*" > "$DOWNLOAD_LOG"\n'
                  'while [ "$1" != "--output" ]; do shift; done\n: > "$2"')
        self.tool("sha1sum", "exit 0")
        self.tool(
            "unzip",
            'while [ "$1" != "-d" ]; do shift; done\n'
            'dest="$2/android-ndk-$TEST_NDK_RELEASE"\n'
            'bin="$dest/toolchains/llvm/prebuilt/$TEST_NDK_PREBUILT/bin"\n'
            'mkdir -p "$bin"\n'
            'echo "Pkg.Revision = $TEST_NDK_REVISION" > "$dest/source.properties"\n'
            ': > "$bin/aarch64-linux-android29-clang"\n'
            'chmod +x "$bin/aarch64-linux-android29-clang"',
        )

    def set_host(self, system, machine):
        self.tool("uname", f'if [ "${{1-}}" = "-s" ]; then echo {system}; else echo {machine}; fi')

    def tool(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\nset -eu\n{body}\n")
        path.chmod(0o755)

    def run_script(self):
        return subprocess.run(
            [str(SCRIPT), "--work", str(self.work)],
            env=self.env,
            text=True,
            capture_output=True,
        )

    def test_install_and_reuse(self):
        first = self.run_script()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue((self.work / "ndk" / VERSION / "source.properties").is_file())
        self.assertIn("android-ndk-r31-beta1-linux-x86_64.zip",
                      (self.root / "download.log").read_text())
        self.tool("curl", "exit 99")
        second = self.run_script()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("already installed", second.stdout)

    def test_checksum_failure_cleans_stage(self):
        self.tool("sha1sum", "exit 1")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.work / "ndk").iterdir()), [])

    def test_refuses_existing_destination(self):
        dest = self.work / "ndk" / VERSION
        dest.mkdir(parents=True)
        marker = dest / "keep"
        marker.write_text("unchanged")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing destination", result.stderr)
        self.assertEqual(marker.read_text(), "unchanged")

    def test_refuses_unsupported_host(self):
        self.set_host("Linux", "riscv64")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported NDK host", result.stderr)
        self.assertFalse(self.work.exists())

    def test_installs_and_reuses_linux_arm64_archive(self):
        self.set_host("Linux", "aarch64")
        self.env["TEST_NDK_PREBUILT"] = "linux-arm64"
        first = self.run_script()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(
            (self.work / "ndk" / VERSION /
             "toolchains/llvm/prebuilt/linux-arm64/bin/aarch64-linux-android29-clang").is_file()
        )
        self.assertIn("android-ndk-r31-beta1-linux-arm64.zip",
                      (self.root / "download.log").read_text())
        self.tool("curl", "exit 99")
        self.assertEqual(self.run_script().returncode, 0)

    def test_refuses_reuse_of_another_hosts_toolchain(self):
        dest = self.work / "ndk" / VERSION
        bin_dir = dest / "toolchains/llvm/prebuilt/darwin-x86_64/bin"
        bin_dir.mkdir(parents=True)
        (dest / "source.properties").write_text(f"Pkg.Revision = {VERSION}-beta1\n")
        compiler = bin_dir / "aarch64-linux-android29-clang"
        compiler.touch()
        compiler.chmod(0o755)
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing destination", result.stderr)
        self.assertTrue(compiler.exists())
        self.assertFalse((self.root / "download.log").exists())

    def test_installs_and_reuses_macos_apple_silicon_archive(self):
        self.set_host("Darwin", "arm64")
        self.env.update(TEST_NDK_RELEASE="r30", TEST_NDK_REVISION="30.0.16248370",
                        TEST_NDK_PREBUILT="darwin-x86_64")
        (self.bin / "sha1sum").unlink()
        self.env["PATH"] = str(self.bin)
        for name in ("dirname", "mkdir", "mktemp", "awk", "grep", "mv", "rm", "chmod"):
            target = shutil.which(name)
            self.assertIsNotNone(target, name)
            (self.bin / name).symlink_to(target)
        self.tool(
            "shasum",
            'printf "%s  %s\\n" c060be96767eefbb8e0a27796d6f43115fc1a0c4 "$2"',
        )
        first = self.run_script()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(
            (self.work / "ndk/30.0.16248370" /
             "toolchains/llvm/prebuilt/darwin-x86_64/bin/aarch64-linux-android29-clang").is_file()
        )
        second = self.run_script()
        self.assertEqual(second.returncode, 0, second.stderr)

    def test_rejects_missing_argument(self):
        result = subprocess.run([str(SCRIPT), "--work"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
