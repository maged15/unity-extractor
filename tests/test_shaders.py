"""Checks of the shader rebuild on programs made up on the spot: python -m unittest discover tests"""
import collections, struct, sys, tempfile, types, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'shader_rebuild')]
import cross, naming, plan, rebuild, rebuild_compute, shaderlab, smolv, spirv, unity_shader as us  # noqa: E401,E402
import gl_depth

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


GEOMETRY = '''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
layout(location = 0) out vec4 vs_COLOR0;
void main()
{
    gl_Position = in_POSITION0;
    vs_COLOR0 = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
layout(location = 0) in vec4 gs_COLOR0;
layout(location = 0) out vec4 SV_Target0;
void main()
{
    SV_Target0 = gs_COLOR0;
    return;
}
#endif
#ifdef GEOMETRY
#version 410
layout(location = 0) in vec4 vs_COLOR0 [1];
layout(invocations = 2) in;
layout(lines) in;
layout(line_strip) out;
layout(location = 0) out vec4 gs_COLOR0;
layout(max_vertices = 3) out;
void main()
{
    gl_Position = gl_in[1].gl_Position;
    gs_COLOR0 = vs_COLOR0[0];
    gl_PrimitiveID = gl_PrimitiveIDIn + gl_InvocationID;
    EmitVertex();
    EndPrimitive();
    return;
}
#endif
'''


class Geometry(unittest.TestCase):
    def test_glsl_becomes_a_stream_function_between_the_stages(self):
        stages = cross.opengl(GEOMETRY)
        shared = cross.links({k: [v] for k, v in stages.items()})
        v, g, f = (stages[s].finish(shared) for s in ('vertex', 'geometry', 'fragment'))
        for line in ('[instance(2)]', '[maxvertexcount(3)]', 'line StageIn i[2]', 'inout LineStream<StageOut> gs_stream', 'uint gl_PrimitiveIDIn_in : SV_PrimitiveID',
                     'uint gl_InvocationID_in : SV_GSInstanceID', 'gs_stream.Append(gl_vertex());', 'gs_stream.RestartStrip();', 'vs_COLOR0[k] = i[k].m0;', 'gl_in_Position[k] = i[k].m1;'):
            self.assertIn(line, g)
        # both sides of each join declare the same list, positions included for the program that reads them
        member = 'float4 m1 : SV_Position;'
        self.assertIn(member, v)
        self.assertIn(member, g)
        self.assertIn('float4 m0 : COLOR0;', f)


def assembled(*instructions):
    """A SPIR-V module of (opcode, operands...) words."""
    words = [0x07230203, 0x10000, 0, 100, 0]
    for op, *operands in instructions:
        words += [(len(operands) + 1) << 16 | op, *operands]
    return words


def string(text):
    raw = text.encode() + bytes(4 - len(text) % 4)
    return struct.unpack(f'<{len(raw) // 4}I', raw)


class VulkanGeometry(unittest.TestCase):
    def test_the_flip_around_each_vertex_goes_and_the_layout_is_kept(self):
        # one point in, two strips' worth of calls; gl_Position.y is turned before EmitVertex and back after it
        module = assembled(
            (15, 3, 1, *string('main'), 10, 11), (16, 1, 19), (16, 1, 29), (16, 1, 26, 3), (16, 1, 0, 2),
            (72, 20, 0, 11, 0), (71, 20, 2),
            (19, 2), (33, 3, 2), (22, 4, 32), (23, 5, 4, 4), (21, 6, 32, 1), (43, 6, 7, 1), (43, 6, 8, 0),
            (30, 20, 5), (28, 21, 20, 7), (32, 22, 1, 21), (32, 23, 3, 20), (32, 24, 1, 5), (32, 25, 3, 5), (32, 26, 3, 4),
            (59, 22, 10, 1), (59, 23, 11, 3),
            (54, 2, 1, 0, 3), (248, 30),
            (65, 24, 31, 10, 8, 8), (61, 5, 32, 31), (65, 25, 33, 11, 8), (62, 33, 32),
            (65, 26, 34, 11, 8, 7), (61, 4, 35, 34), (127, 4, 36, 35), (62, 34, 36), (218,),
            (61, 4, 37, 34), (127, 4, 38, 37), (62, 34, 38), (219,),
            (253,), (56,))
        program = spirv.Vulkan(module, types.SimpleNamespace())
        text = program.finish()
        for line in ('[instance(2)]', '[maxvertexcount(3)]', 'point StageIn i[1]', 'inout TriangleStream<StageOut> gs_stream', 'gs_stream.Append(gl_vertex());', 'gs_stream.RestartStrip();'):
            self.assertIn(line, text)
        self.assertNotIn('gl_Position.y = -', text)


TESSELLATION = '''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
layout(location = 0) out vec4 vs_TEXCOORD0;
void main()
{
    vs_TEXCOORD0 = in_POSITION0;
    return;
}
#endif
#ifdef HULL
#version 410
layout(vertices=3) out;
layout(location = 0) in vec4 vs_TEXCOORD0[];
layout(location = 0) out vec4 hs_TEXCOORD0[];
patch out vec3 hs_patchTEXCOORD3;
void control_point()
{
    hs_TEXCOORD0[gl_InvocationID] = vs_TEXCOORD0[gl_InvocationID];
}
void fork_phase1()
{
    gl_TessLevelOuter[0] = vs_TEXCOORD0[0].x;
    hs_patchTEXCOORD3 = vs_TEXCOORD0[1].xyz;
}
void main()
{
    control_point();
    barrier();
    if (gl_InvocationID == 0) {
        fork_phase1();
    }
}
#endif
#ifdef DOMAIN
#version 410
layout(triangles) in;
layout(fractional_even_spacing) in;
layout(cw) in;
layout(location = 0) in vec4 hs_TEXCOORD0[];
patch in vec3 hs_patchTEXCOORD3;
void main()
{
    gl_Position = hs_TEXCOORD0[0] * gl_TessCoord.x + vec4(hs_patchTEXCOORD3, 0.0);
    return;
}
#endif
'''

BIAS = '''#ifdef VERTEX
#version 410
uniform vec4 unity_LightShadowBias;
uniform vec4 unity_FogParams;
in vec4 in_POSITION0;
layout(location = 0) out float vs_TEXCOORD1;
layout(location = 1) out float vs_TEXCOORD2;
vec4 u_xlat0;
float u_xlat1;
float u_xlat2;
void main()
{
    u_xlat0 = in_POSITION0;
    u_xlat1 = unity_LightShadowBias.x / u_xlat0.w;
    u_xlat1 = clamp(u_xlat1, 0.0, 1.0);
    u_xlat2 = u_xlat0.z + u_xlat1;
    u_xlat1 = max((-u_xlat0.w), u_xlat2);
    gl_Position = u_xlat0;
    vs_TEXCOORD1 = u_xlat0.z;
    vs_TEXCOORD2 = u_xlat0.z;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
uniform vec4 unity_FogParams;
uniform sampler2D _CameraDepthTexture;
layout(location = 0) in float vs_TEXCOORD1;
layout(location = 1) in float vs_TEXCOORD2;
layout(location = 0) out vec4 SV_Target0;
vec4 u_xlat0;
bool u_xlatb0;
void main()
{
    u_xlat0 = texture(_CameraDepthTexture, vec2(vs_TEXCOORD2, 0.0));
    u_xlatb0 = u_xlat0.x==1.0;
    SV_Target0 = vec4(vs_TEXCOORD1 * unity_FogParams.z + unity_FogParams.w);
    return;
}
#endif
'''


class Tessellation(unittest.TestCase):
    def test_hull_is_cut_at_its_barrier_and_takes_the_layout_of_the_domain(self):
        stages = cross.opengl(TESSELLATION)
        shared = cross.links({k: [v] for k, v in stages.items()})
        hull, domain = (stages[s].finish(shared) for s in ('hull', 'domain'))
        for line in ('[domain("tri")]', '[partitioning("fractional_even")]', '[outputtopology("triangle_ccw")]', '[outputcontrolpoints(3)]',
                     '[patchconstantfunc("patch_constants")]', 'InputPatch<StageIn, 3> patch', 'uint id : SV_OutputControlPointID', 'void gl_patch()', 'o.c0 = hs_patchTEXCOORD3;'):
            self.assertIn(line, hull)
        self.assertNotIn('barrier', hull)
        for line in ('[domain("tri")]', 'const OutputPatch<StageIn, 3> patch', 'float3 location : SV_DomainLocation', 'hs_patchTEXCOORD3 = f.c0;'):
            self.assertIn(line, domain)

    def test_a_cut_at_a_barrier_keeps_the_local_variables_on_both_sides(self):
        body = 'void gl_main()\n{\n\tint i1;\n\ti1 = 0;\n\tbarrier();\n\tif (gl_InvocationID == 0)\n\t{\n\t\ti1 = 1;\n\t}\n}'
        self.assertEqual(cross.split_at_barrier(body), 'void gl_main()\n{\n\tint i1;\n\ti1 = 0;\n}\nvoid gl_patch()\n{\n\tint i1;\n\t\ti1 = 1;\n}')


class OlderState(unittest.TestCase):
    def test_a_pass_state_without_the_conservative_field_is_read(self):
        num = lambda v: {'val': v, 'name': '<noninit>'}
        blend = {k: num(v) for k, v in (('srcBlend', 1), ('destBlend', 0), ('srcBlendAlpha', 1), ('destBlendAlpha', 0), ('blendOp', 0), ('blendOpAlpha', 0), ('colMask', 15))}
        stencil = {k: num(v) for k, v in (('pass', 0), ('fail', 0), ('zFail', 0), ('comp', 8))}
        state = {'rtSeparateBlend': False, 'rtBlend0': blend, 'zClip': num(1), 'zTest': num(4), 'zWrite': num(1), 'culling': num(2), 'offsetFactor': num(0), 'offsetUnits': num(0),
                 'alphaToMask': num(0), 'stencilOp': stencil, 'stencilOpFront': stencil, 'stencilOpBack': stencil, 'stencilRef': num(0), 'stencilReadMask': num(255),
                 'stencilWriteMask': num(255), 'lighting': False, 'fogMode': -1}
        self.assertEqual(shaderlab.state_lines(state), [])
        self.assertEqual(shaderlab.state_lines({**state, 'zTest': num(0)}), ['ZTest Off'])


class OpenGLDepth(unittest.TestCase):
    def test_folded_depth_macros_are_written_for_both_directions(self):
        stages = cross.opengl(BIAS)
        notes = gl_depth.unfold(stages)
        vertex, fragment = (stages[s].finish() for s in ('vertex', 'fragment'))
        self.assertIn('max(-1.0, min(u_xlat1, 0.0));', vertex)
        self.assertIn('u_xlat1 = min(u_xlat2, u_xlat0.w);', vertex)
        self.assertIn('vs_TEXCOORD1 = max((1.0 - u_xlat0.z / _ProjectionParams.y) * _ProjectionParams.z, 0.0);', vertex)      # it goes into fog
        self.assertIn('float4 _ProjectionParams;', vertex)
        self.assertEqual(vertex.count('vs_TEXCOORD2 = u_xlat0.z;'), 1)                                                        # its use is unknown
        self.assertIn('(1.0 - u_xlat0.x) == 1.0', fragment)
        self.assertIn('u_xlatb0 = u_xlat0.x == 1.0;', fragment)                                                               # the OpenGL side is as it was
        self.assertEqual(notes, ['clip space depth used by the vertex program'])


class ComputeLayouts(unittest.TestCase):
    """The three ways Unity has stored a compute kernel, on invented records."""
    VARIANT = {'constantBuffers': [{'name': 'Globals', 'byteSize': 16, 'params': []}]}
    PROGRAM = {'code': [1], 'cbs': [{'name': 'Globals', 'bindPoint': 0}]}

    def kernels(self, kernel):
        return rebuild_compute.kernels({**self.VARIANT, 'kernels': [kernel]})[0]

    def test_2019_has_one_program_and_no_keywords(self):
        k = self.kernels({'name': 'Run', **self.PROGRAM})
        self.assertEqual((k['globalKeywords'], k['localKeywords'], k['variantIndices']), ([], [], [('', 0)]))
        self.assertEqual(k['uniqueVariants'][0]['cbVariantIndices'], [0])

    def test_2020_maps_keywords_to_programs(self):
        k = self.kernels({'name': 'Run', 'variantMap': [('', self.PROGRAM), ('FAST', {**self.PROGRAM, 'code': [2]})], 'globalKeywords': ['FAST'], 'localKeywords': []})
        self.assertEqual(k['variantIndices'], [('', 0), ('FAST', 1)])
        self.assertEqual([u['code'] for u in k['uniqueVariants']], [[1], [2]])

    def test_2022_is_left_as_it_is(self):
        unique = {**self.PROGRAM, 'cbVariantIndices': [0]}
        kernel = {'name': 'Run', 'uniqueVariants': [unique], 'variantIndices': [('', 0)], 'globalKeywords': [], 'localKeywords': []}
        self.assertEqual(self.kernels(kernel), kernel)


class PackedSpirv(unittest.TestCase):
    """Both versions of the SMOL-V packing, on a few invented instructions."""
    def packed(self, version):
        def var(v):
            out = bytearray()
            while v > 127:
                out.append(v & 127 | 128)
                v >>= 7
            return bytes(out + bytes([v]))

        def head(op, words):
            swapped, length = smolv.SWAPS.get(op, op), words - 1 - smolv.LONGER.get(op, 0)
            return var((swapped & 0xfff0) << 4 | swapped & 15 | (length & 15) << 4 | length >> 4 << 20)
        zig = lambda v: v * 2 if v >= 0 else -v * 2 - 1
        plain = (lambda v: v) if not version >> 24 else zig                  # the first version writes these unsigned
        body = head(71, 3) + var(plain(7)) + var(30) + head(248, 2) + var(zig(9)) + head(61, 4) + var(3) + var(zig(1)) + var(plain(3)) + head(249, 2) + var(zig(-2))
        return struct.pack('<6I', smolv.MAGIC, version, 0, 100, 0, (5 + 3 + 2 + 4 + 2) * 4) + body

    def test_both_versions_give_the_same_words(self):
        want = [3 << 16 | 71, 7, 30, 2 << 16 | 248, 9, 4 << 16 | 61, 3, 10, 7, 2 << 16 | 249, 12]
        for version in (0x00010000, 0x01010000):
            self.assertEqual(smolv.decode(self.packed(version))[5:], want, hex(version))


def wide(keyword):
    """A GL entry with a geometry program whose variant `keyword` hands one more varying on."""
    more = f'layout(location = 1) out vec4 gs_{keyword};\n' if keyword else ''
    taken = f'layout(location = 1) in vec4 gs_{keyword};\n' if keyword else ''
    return cross.opengl('''#ifdef VERTEX
#version 410
in vec4 in_POSITION0;
void main()
{
    gl_Position = in_POSITION0;
    return;
}
#endif
#ifdef FRAGMENT
#version 410
layout(location = 0) out vec4 SV_Target0;
''' + taken + '''void main()
{
    SV_Target0 = ''' + (f'gs_{keyword}' if keyword else 'vec4(1.0, 1.0, 1.0, 1.0)') + ''';
    return;
}
#endif
#ifdef GEOMETRY
#version 410
layout(points) in;
layout(points) out;
''' + more + '''layout(max_vertices = 1) out;
void main()
{
    gl_Position = gl_in[0].gl_Position;
    ''' + (f'gs_{keyword} = gl_in[0].gl_Position;' if keyword else '') + '''
    EmitVertex();
    return;
}
#endif
''')


class Linking(unittest.TestCase):
    def test_each_keyword_combination_agrees_on_its_own_varyings(self):
        programs = {k: wide(k) for k in ('', 'TEXCOORD4', 'TEXCOORD5')}
        variant = lambda stage, k: types.SimpleNamespace(program=programs[k][stage], keywords=frozenset({k} - {''}))
        stages = {s: [variant(n, k) for k in programs] for s, n in (('progGeometry', 'geometry'), ('progFragment', 'fragment'))}
        stages['progVertex'] = [variant('vertex', '')]
        sets = lambda *k: {frozenset({x} - {''}) for x in k}
        plan = types.SimpleNamespace(stages=stages, combos=sets(*programs), relevant={s: set().union(*(v.keywords for v in vs)) for s, vs in stages.items()})
        texts, fallback = rebuild.linked(plan)
        self.assertEqual([(k, r) for k, r, _, _ in texts['progVertex']], [(frozenset(), set())])     # the same in all, so picked by nothing
        for keywords, _, _, text in texts['progGeometry']:
            self.assertEqual([x for x in ('TEXCOORD4', 'TEXCOORD5') if f': {x};' in text], sorted(keywords))
        self.assertEqual(fallback['progGeometry'], next(t for k, _, _, t in texts['progGeometry'] if not k))


class PassMacros(unittest.TestCase):
    def test_a_pass_macro_listed_as_a_keyword_is_not_declared(self):
        keys = ['SHADOWS_DEPTH', 'SHADOWS_CUBE', 'UNITY_PASS_SHADOWCASTER']
        variant = lambda *k: types.SimpleNamespace(keywords=frozenset(k), gpu_type=17)
        shipped = {stage: [variant(k, keys[2]) for k in keys[:2]] for stage in ('progVertex', 'progFragment')}
        old, us.stage_variants = us.stage_variants, lambda blob, p, stage, names: p.get(stage, [])
        try:
            made = plan.plan_pass(types.SimpleNamespace(platform=us.D3D11), shipped, keys, [0, 0, 0])
        finally:
            us.stage_variants = old
        self.assertEqual(made.declarations, ['#pragma multi_compile SHADOWS_CUBE SHADOWS_DEPTH'])
        self.assertEqual(made.defined, {keys[2]})
        self.assertEqual(sorted(map(sorted, made.combos)), [['SHADOWS_CUBE'], ['SHADOWS_DEPTH']])
        self.assertEqual(sorted(sorted(v.keywords) for v in made.stages['progVertex']), [['SHADOWS_CUBE'], ['SHADOWS_DEPTH']])


class Report(unittest.TestCase):
    def test_a_depth_use_that_was_not_recognised_reaches_the_report(self):
        try:
            import raw_files
        except ImportError:
            self.skipTest('UnityPy is not installed')
        tree = {'m_ParsedForm': {'m_Name': 'Lab/Depth'}}
        sf = types.SimpleNamespace(name='level0', objects={1: types.SimpleNamespace(read_typetree=lambda: tree)})
        keep = raw_files.shader_tools
        for found in (['a raw depth value used in an unknown way'], None):
            entry = {'programs': 2, **({'depth_not_recognised': found} if found else {})}
            raw_files.shader_tools = lambda: types.SimpleNamespace(rebuild=lambda *a, e=entry: e)
            try:
                with tempfile.TemporaryDirectory() as out:
                    r = types.SimpleNamespace(a=types.SimpleNamespace(no_shaders=False), out=Path(out), w=types.SimpleNamespace(folder=lambda p: (Path(out) / p).mkdir(parents=True, exist_ok=True)),
                                              variants={}, d3dasm=None, stats=collections.Counter(), notes=collections.defaultdict(list))
                    raw_files.shader(r, sf, 1, types.SimpleNamespace(rel='Assets/A.shader', guid='0' * 32))
                    self.assertEqual(dict(r.notes), {'shader with a depth use to check on other graphics APIs': ['Lab/Depth: a raw depth value used in an unknown way']} if found else {})
                    self.assertEqual(r.stats['shader programs decompiled'], 2)
            finally:
                raw_files.shader_tools = keep


class ReducedPrecision(unittest.TestCase):
    def test_glsl_qualifiers_become_minimum_precision_types(self):
        stages = cross.opengl(GLSL)
        shared = cross.links({k: [v] for k, v in stages.items()})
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
