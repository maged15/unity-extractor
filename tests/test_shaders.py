"""Checks of the shader rebuild on programs made up on the spot: python -m unittest discover tests"""
import struct, sys, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'shader_rebuild')]
import cross, naming, rebuild, spirv, unity_shader as us  # noqa: E401,E402

GLSL = '''#ifdef VERTEX
#version 310 es
uniform mediump vec4 _Tint;
in highp vec4 in_POSITION0;
out mediump vec4 vs_COLOR0;
void main()
{
    vs_COLOR0 = _Tint;
    gl_Position = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 310 es
uniform mediump float _Count;
uniform lowp sampler2D _MainTex;
in mediump vec4 vs_COLOR0;
layout(location = 0) out mediump vec4 SV_Target0;
mediump vec3 u_xlat16_0;
mediump int u_xlati16_1;
highp float u_xlat2;
void main()
{
    u_xlat16_0.xyz = texture(_MainTex, vs_COLOR0.xy).xyz * vec3(_Count) + vec3(0.25, 0.5, 1.0);
    u_xlati16_1 = int(u_xlat16_0.x);
    u_xlat2 = vs_COLOR0.x * 0.1;
    SV_Target0 = vec4(u_xlat16_0.xyz, u_xlat2);
    return;
}
#endif
'''

METAL = '''#include <metal_stdlib>
using namespace metal;
struct Mtl_FragmentIn
{
    ushort TEXCOORD0 [[ user(TEXCOORD0) ]] [[ flat ]];
    half3 COLOR0 [[ user(COLOR0) ]] ;
};
struct Mtl_FragmentOut
{
    half4 SV_Target0 [[ color(0) ]];
};
fragment Mtl_FragmentOut xlatMtlMain(
    Mtl_FragmentIn input [[ stage_in ]])
{
    Mtl_FragmentOut output;
    short u_xlati16_0;
    bool u_xlatb1;
    u_xlati16_0 = short(int(input.TEXCOORD0) + 2);
    u_xlatb1 = 0x3<int(u_xlati16_0);
    output.SV_Target0.xyz = input.COLOR0.xyz + float3(0.25, 0.25, 0.25);
    output.SV_Target0.w = half(float(u_xlatb1));
    return output;
}
'''


def container(*names):
    """A DXBC container with empty chunks of these names."""
    offsets = [32 + 4 * len(names) + 8 * i for i in range(len(names))]
    body = struct.pack(f'<{len(names)}I', *offsets) + b''.join(n + struct.pack('<I', 0) for n in names)
    return b'DXBC' + bytes(16) + struct.pack('<III', 1, 32 + len(body), len(names)) + body


class Direct3D12(unittest.TestCase):
    def test_dxil_is_named_and_plain_bytecode_is_not(self):
        plain = container(b'ISGN', b'SHEX')
        self.assertEqual(us._program_dxbc(b'head' + plain + b'tail'), plain)
        with self.assertRaisesRegex(rebuild.RebuildError, 'DXIL'):
            rebuild.decompile(us._program_dxbc(b'head' + container(b'ISG1', b'DXIL')), 'unused')


class ReducedPrecision(unittest.TestCase):
    def test_glsl_qualifiers_become_minimum_precision_types(self):
        stages = cross.opengl(GLSL)
        shared = cross.link([stages['vertex']], [stages['fragment']])
        v, f = stages['vertex'].finish(shared), stages['fragment'].finish(shared)
        for line in ('min16float4 _Tint;', 'static min16float4 vs_COLOR0;', 'static float4 in_POSITION0;'):
            self.assertIn(line, v)
        for line in ('min16float _Count;', 'Texture2D<min10float4> _MainTex;', 'static min16float3 u_xlat16_0;',
                     'static min16int u_xlati16_1;', 'static float u_xlat2;', 'min16float4 m0 : SV_Target0;'):
            self.assertIn(line, f)
        # a constructor has the precision of what goes in, and a constant that of the other side
        self.assertIn('(min16float3)_Count', f)
        self.assertIn('min16float3(0.25, 0.5, 1.0)', f)
        self.assertIn('(min16int)u_xlat16_0.x', f)

    def test_a_constant_that_16_bits_would_change_stays_full(self):
        self.assertTrue(cross.half_holds('0.25') and cross.half_holds('100.0'))
        self.assertFalse(cross.half_holds('0.1'))
        low = cross.E('a', cross.replace(cross.num('float', 2), low='min16float'))
        self.assertEqual(cross.matched(low, cross.E('float2(0.1, 0.5)', cross.num('float', 2)))[2], '')
        self.assertEqual(cross.matched(low, cross.E('b', cross.num('float', 2)))[1].text, 'b')

    def test_metal_types_keep_their_width_and_casts_still_widen(self):
        text = cross.Metal(METAL, 'fragment').finish()
        for line in ('min16uint m', 'min16float3 m', 'min16int u_xlati16_0;', '(min16int)(((int)in_TEXCOORD0) + 2)'):
            self.assertIn(line, text)
        self.assertIn('3 < ((int)u_xlati16_0)', text)             # `0x3` would compare unsigned in HLSL
        self.assertIn('float3(0.25, 0.25, 0.25)', text)
        self.assertNotIn('min16float3(0.25', text)

    def test_relaxed_precision_marks_values_and_members(self):
        module = types.SimpleNamespace(decor={5: {0: []}}, fields={7: {1: {0: []}}})
        relaxed = lambda *a: spirv.Vulkan.relaxed(module, *a)
        self.assertEqual(relaxed(cross.num('float', 3), 5).text, 'min16float3')
        self.assertEqual(relaxed(cross.num('uint'), 6).text, 'uint')
        self.assertEqual(relaxed(cross.num('int'), 7, 1).text, 'min16int')
        self.assertEqual(relaxed(cross.num('int'), 7, 0).text, 'int')

    def test_direct3d_fields_are_declared_at_the_precision_they_are_read_with(self):
        field = lambda name, offset, cols: us.Param(name=name, offset=offset, kind='float', rows=1, cols=cols, array=0, matrix=False)
        buffer = us.ConstantBuffer('$Globals', 32, {'_Color': field('_Color', 0, 4), '_Count': field('_Count', 16, 1), '_Full': field('_Full', 24, 1)})
        maps = {0: naming.BufferMap(buffer)}
        left = naming._minimum_precision(maps, '// minimum precision: cb0[0].x min16float\n// minimum precision: cb0[1].x min16float\n// minimum precision: cb0[1].y min16int\nrest\n')
        self.assertEqual(left, 'rest\n')
        kinds = {p.offset: p.kind for p in maps[0].buffer.params.values()}
        self.assertEqual(kinds, {0: 'min16float', 16: 'min16float', 20: 'min16int', 24: 'float'})
        self.assertEqual(buffer.params['_Count'].kind, 'float')             # the shared record is left alone
        declared = '\n'.join(naming.buffer_declarations(maps[0].buffer, 0, set()))
        for line in ('min16float4 _Color;', 'min16float _Count;', 'min16int ', 'float _Full;'):
            self.assertIn(line, declared)


if __name__ == '__main__':
    unittest.main()
