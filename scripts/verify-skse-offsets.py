# SPDX-LICENSE-IDENTIFIER: 0BSD
"""
Statically sanity-checks the SKSE offsets in `mod/skse64/hacks/offsets.d` for one target-tag against an SKSE DLL.

S.L.A.C.K. patches the SKSE DLL at these offsets without checking the original bytes first,
so a wrong offset means a crash or corrupted cosave. This script checks that:
  - the provider in .rdata holds the expected SKSE version;
  - each patched call-site is a `call rel32`, and each patched LEA is a RIP-relative `lea r64`;
  - the targets of those instructions agree with the other offsets (e.g. the provider LEA points at the provider,
    the fflush call-sites call fflush, the cosave call-sites call the cosave functions);
  - each .data offset is referenced by RIP-relative code in .text.

Usage: python scripts/verify-skse-offsets.py <path to skse64_1_6_1170.dll> [target-tag]
"""

import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_offsets(tag):
	source = (ROOT / 'mod/skse64/hacks/offsets.d').read_text(encoding='utf-8')
	table = source.split('enum SKSE64VersionedOffsets skse64VersionedOffsets = {', 1)[1].split('};', 1)[0]
	offsets = {}
	for line in table.splitlines():
		m = re.match(r'\s*(\w+): \{(.*)\}', line)
		if m:
			values = dict(re.findall(r'(\w+): (0x[0-9a-fA-F]+)', m.group(2)))
			offsets[m.group(1)] = int(values[tag], 16)
	return offsets


def load_expected_version(tag):
	source = (ROOT / 'mod/skse64/hacks/versioning.d').read_text(encoding='utf-8')
	m = re.search(r'targetedSKSETag == "' + re.escape(tag) + r'"\)\s*\{\s*enum uint expectedSKSE64Version = (0x[0-9a-fA-F_]+);', source)
	return int(m.group(1).replace('_', ''), 16) if m else None


class PE:
	def __init__(self, data):
		self.data = data
		pe = struct.unpack_from('<I', data, 0x3C)[0]
		assert data[pe:pe + 4] == b'PE\0\0', 'Not a PE file.'
		count = struct.unpack_from('<H', data, pe + 6)[0]
		optional_size = struct.unpack_from('<H', data, pe + 20)[0]
		table = pe + 24 + optional_size
		self.sections = {}
		for i in range(count):
			name, vsize, va, rsize, raw = struct.unpack_from('<8sIIII', data, table + 40 * i)
			self.sections[name.rstrip(b'\0').decode()] = (va, vsize, raw, rsize)

	def rva(self, section, offset):
		return self.sections[section][0] + offset

	def read(self, rva, size):
		for va, vsize, raw, rsize in self.sections.values():
			if va <= rva < va + max(vsize, rsize):
				return self.data[raw + rva - va: raw + rva - va + size]
		raise ValueError(f'RVA 0x{rva:x} is outside every section.')

	def section_of(self, rva):
		for name, (va, vsize, _, _) in self.sections.items():
			if va <= rva < va + vsize:
				return name
		return None


def main():
	if len(sys.argv) < 2:
		print(__doc__)
		return 2

	tag = sys.argv[2] if len(sys.argv) > 2 else 'ae1170_skse226'
	pe = PE(pathlib.Path(sys.argv[1]).read_bytes())
	o = load_offsets(tag)
	failures = 0

	def check(ok, message):
		nonlocal failures
		print(('  ok    ' if ok else '  FAIL  ') + message)
		failures += not ok

	def text(name):
		return pe.rva('.text', o[name])

	def call_target(name):
		at = text(name)
		code = pe.read(at, 5)
		check(code[0] == 0xE8, f'{name} (.text+0x{o[name]:x}) is a call rel32 [{code.hex(" ")}]')
		return at + 5 + struct.unpack_from('<i', code, 1)[0]

	def lea_target(name):
		at = text(name)
		code = pe.read(at, 7)
		is_lea = (code[0] & 0xF8) == 0x48 and code[1] == 0x8D and (code[2] & 0xC7) == 0x05
		check(is_lea, f'{name} (.text+0x{o[name]:x}) is a RIP-relative lea r64 [{code.hex(" ")}]')
		return at + 7 + struct.unpack_from('<i', code, 3)[0]

	print(f'Checking the "{tag}" offsets.')
	print(f'Sections: ' + ', '.join(f'{n} @ 0x{v[0]:x}' for n, v in pe.sections.items()))

	print('Provider:')
	provider = pe.rva('.rdata', o['globalSKSE64Provider'])
	version = struct.unpack('<I', pe.read(provider, 4))[0]
	expected = load_expected_version(tag)
	check(expected is None or version == expected, f'globalSKSE64Provider.skse64Version = 0x{version:08x} (expected 0x{expected or 0:08x})')
	check(lea_target('supplyProviderLEA') == provider, 'supplyProviderLEA points at globalSKSE64Provider')

	print('Cosave functions:')
	check(call_target('createCosaveCall') == text('createCosave'), 'createCosaveCall calls createCosave')
	check(call_target('restoreCosaveCall') == text('restoreCosave'), 'restoreCosaveCall calls restoreCosave')

	print('Log file flushing:')
	for name in ('fflushCall0', 'fflushCall1', 'fflushCall2'):
		check(call_target(name) == text('fflush'), f'{name} calls fflush')

	print('Serialisation callbacks and messages:')
	for name in ('supplySaveCallbackLEA', 'supplyLoadCallbackLEA'):
		target = lea_target(name)
		check(pe.section_of(target) == '.text', f'{name} points into .text (0x{target:x})')
	emits = set()
	for name in ('emitSaveMessageCall', 'emitPreLoadMessageCall', 'emitProLoadMessageCall'):
		target = call_target(name)
		check(pe.section_of(target) == '.text', f'{name} calls into .text (0x{target:x})')
		emits.add(target)
	check(len(emits) == 1, 'the three emit*MessageCall sites call the same function')

	print('consolePrint:')
	console_print = text('consolePrint')
	tva, tsize, traw, _ = pe.sections['.text']
	body = pe.data[traw:traw + tsize]
	callers = sum(
		1 for i in range(len(body) - 5)
		if body[i] == 0xE8 and tva + i + 5 + struct.unpack_from('<i', body, i + 1)[0] == console_print
	)
	check(callers > 0, f'consolePrint is called from {callers} place(s)')

	print('.data references (RIP-relative accesses from .text):')
	for name in ('loadedPlugins', 'pluginBeingLoaded', 'pluginBeingLoadedIndex', 'cosaveSavePath', 'cosaveAwarePlugins', 'logFileStdioHandle'):
		if o.get(name, 0) == 0:
			continue
		target = pe.rva('.data', o[name])
		hits = 0
		for i in range(len(body) - 4):
			end = tva + i + 4 + struct.unpack_from('<i', body, i)[0]
			if target - end in (0, 1, 2, 4):
				hits += 1
		check(hits > 0, f'{name} (.data+0x{o[name]:x}) is referenced {hits} time(s)')

	print()
	print('All checks passed.' if failures == 0 else f'{failures} check(s) FAILED. Do not use this build.')
	return 1 if failures else 0


if __name__ == '__main__':
	sys.exit(main())
