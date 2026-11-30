import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


HARNESS = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "compiler/shader_enums.h"

bool pan_use_kraid(unsigned arch, mesa_shader_stage stage, bool internal);
uint32_t pan_get_compiler_flags(unsigned arch);
uint32_t bifrost_get_compiler_flags(void);
uint32_t kraid_get_compiler_flags(void);
uint32_t midgard_get_compiler_flags(void);

uint32_t bifrost_get_compiler_flags(void) { return 0; }
uint32_t kraid_get_compiler_flags(void) { return 0; }
uint32_t midgard_get_compiler_flags(void) { return 0; }

int main(void)
{
#define SELECT(arch, stage, internal) \
   printf("%d ", pan_use_kraid(arch, MESA_SHADER_##stage, internal))
   SELECT(11, VERTEX, false);
   SELECT(11, FRAGMENT, false);
   SELECT(11, COMPUTE, false);
   SELECT(11, KERNEL, false);
   SELECT(11, VERTEX, true);
   SELECT(11, FRAGMENT, true);
   SELECT(11, COMPUTE, true);
   SELECT(11, GEOMETRY, false);
   SELECT(11, TESS_CTRL, false);
   SELECT(11, TESS_EVAL, false);
   SELECT(8, COMPUTE, false);
   SELECT(9, COMPUTE, false);
   printf("%u\n", (pan_get_compiler_flags(11) >> 18) & 15);
   return 0;
}
"""


class KraidDefaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get("PANVK_MESA_SOURCE")
        build = os.environ.get("PANVK_MESA_HOST_BUILD")
        if not source or not build:
            raise unittest.SkipTest(
                "PANVK_MESA_SOURCE and PANVK_MESA_HOST_BUILD are required")
        cls.source = Path(source).resolve()
        cls.build = Path(build).resolve()
        commands = json.loads((cls.build / "compile_commands.json").read_text())
        entry = next(command for command in commands
                     if command["file"].endswith("/pan_compiler.c"))
        args = shlex.split(entry["command"])
        args = args[:args.index("-MD")]
        cls.tmp = tempfile.TemporaryDirectory(prefix="panvk-kraid-selector-")
        cls.addClassCleanup(cls.tmp.cleanup)
        tmp = Path(cls.tmp.name)
        harness = tmp / "selector.c"
        harness.write_text(HARNESS)
        util = cls.build / "src/util/libmesa_util.a"
        cls.binaries = {}

        def compile_or_link(command):
            result = subprocess.run(command, cwd=cls.build,
                                    capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)

        for enabled in (False, True):
            extra = ["-DPANVK_GLIBC_KRAID_DEFAULT"] if enabled else []
            compiler_obj = tmp / f"compiler-{enabled}.o"
            harness_obj = tmp / f"harness-{enabled}.o"
            binary = tmp / f"selector-{enabled}"
            for input_file, output_file in (
                (cls.source / "src/panfrost/compiler/pan_compiler.c",
                 compiler_obj),
                (harness, harness_obj),
            ):
                compile_or_link(
                    [*args, *extra, "-c", str(input_file), "-o", str(output_file)])
            compile_or_link(
                ["cc", "-Wl,--gc-sections", str(harness_obj), str(compiler_obj),
                 str(util), "-pthread", "-lm", "-ldl", "-lz", "-o", str(binary)])
            cls.binaries[enabled] = binary

    def assert_selection(self, enabled, setting, mask):
        env = os.environ.copy()
        env.pop("PAN_USE_KRAID", None)
        if setting is not None:
            env["PAN_USE_KRAID"] = setting
        result = subprocess.run(
            [str(self.binaries[enabled])], env=env, check=True,
            capture_output=True, text=True)
        cs, fs, vs, internal = (bool(mask & bit) for bit in (1, 2, 4, 8))
        expected = [vs, fs, cs, cs, vs and internal, fs and internal,
                    cs and internal, False, False, False, False, cs, mask]
        self.assertEqual([int(value) for value in result.stdout.split()],
                         [int(value) for value in expected])

    def test_glibc_default_and_runtime_overrides(self):
        for setting, mask in ((None, 15), ("0", 0), ("1", 15), ("all", 15),
                              ("vs,internal", 12), ("cs,fs", 3),
                              ("internal", 8)):
            with self.subTest(setting=setting):
                self.assert_selection(True, setting, mask)

    def test_host_compiler_keeps_its_previous_default(self):
        for setting, mask in ((None, 0), ("0", 0), ("1", 15)):
            with self.subTest(setting=setting):
                self.assert_selection(False, setting, mask)

    def test_android_default_is_preserved(self):
        source = (self.source / "src/panfrost/compiler/pan_compiler.c").read_text()
        start = source.index("#define USE_KRAID_CS")
        end = source.index("static const struct debug_named_value", start)
        code = Path(self.tmp.name) / "android-default.c"
        binary = Path(self.tmp.name) / "android-default"
        code.write_text(source[start:end] +
                        "\nint main(void) { return PAN_USE_KRAID_DEFAULT != 15; }\n")
        result = subprocess.run(
            ["cc", "-D__ANDROID__", str(code), "-o", str(binary)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    unittest.main()
