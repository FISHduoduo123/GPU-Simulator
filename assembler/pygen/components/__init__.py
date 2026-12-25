"""pygen 渲染管线部件库。

- fb     : 帧缓冲 / 显示控制原语（clear、refresh）
- raster : 光栅化（flat_triangle）
"""

from . import fb, raster

__all__ = ["fb", "raster"]
