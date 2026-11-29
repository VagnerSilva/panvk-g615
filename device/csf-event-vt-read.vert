#version 450

layout(set = 0, binding = 0, std430) readonly buffer Words {
    uint values[];
} data;

void main()
{
    uint i = uint(gl_VertexIndex);
    vec2 pixel = vec2(float(i % 64), float(i / 64)) + vec2(0.5);
    vec2 position = pixel / 32.0 - vec2(1.0);
    if (data.values[i] != 1)
        position.x = 2.0;
    gl_Position = vec4(position, 0.5, 1.0);
    gl_PointSize = 1.0;
}
