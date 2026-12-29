# 演示插图与提示词

这组茶铺与瓷猫仅作虚构演示。春秋两张猫图由 ChatGPT 内置图片生成工具制作，右侧机位的第二张沿用第一张作参考。端上直接显示原件，浏览器不会再次调图像服务。两次生成在釉面、纹路和摆位上会有差别，保持角色一致仍需人工选图。下列英文是生成时的实际指令，不包含客户素材。

## 春季主图

[查看 v1 原图](glaze-tea.png)

Use case: photorealistic artisan design object, standalone reference asset for a Chinese tea-shop studio’s ceramic mascot. Deliver ONE original portrait, a square product photograph filling the entire image, no multi-view sheet. A palm-sized, delightfully elegant little hand-thrown ivory porcelain cat figurine, Japanese and Chinese small-batch ceramic craft sensibility, sitting upright on a weathered walnut counter in a warmly lit neighborhood teahouse. The two short rounded front paws sit side by side. It has perfectly simple tiny painted black dot eyes, a tiny warm terracotta triangular nose, a minimal ink cat smile, one small copper-brown hand-painted glaze patch covering the cat’s right ear (viewer’s left), an unpainted ivory left ear (viewer’s right), three fine hand-painted whiskers, a little curling tail near the cat's left foot, expressive hand-formed form. Wear a slim jade-green lightly textured woven linen neckerchief, tied on one side, the only bright color accent and highly visible. No other accessories. A subtle soft shadow, realistic slightly mottled ceramic surface glaze with natural tiny imperfections. Carefully placed centered fully visible figurine, from just below its eye line, near frontal angle. Cat fills about 74 percent of frame height, ears and base comfortably inside frame, no cut off. Softly out of focus warm brown wooden shelves and muted dark celadon pottery in background. Indirect warm window light from left, quiet cinematic editorial art direction, 60mm macro, fine analog grain, luminous whites. It must read crisply at small thumbnail size. No text, no base label, no brand, no logos, no watermarks, no people, no live animals.

## 秋季主图

[查看 v2 原图](glaze-blue.png)

Create the second catalog photograph of this EXACT handmade ivory porcelain cat figurine in the reference, like it is the same physical object with a different outfit for a new tea season. Keep the ceramic shape, warm ivory crackle glaze, size, proportions, front paws, smiling face with dot eyes, three fine whiskers per side, the distinctive brown glaze patch covering only its RIGHT ear (viewer's left), the plain ivory other ear, and direction of curled tail at the viewer's right. Maintain square framing with the full figurine visible and the same tea shop warmth. Replace the green linen neckerchief with a clearly saturated deep cobalt blue linen neckerchief tied in the same place. Rotate the actual figurine slightly to the viewer's RIGHT (the cat's nose points 30 degrees to the right edge) for a 3/4 view retaining both eyes and the brown patch on the left of the viewer's frame. Same walnut counter, with a tiny porcelain celadon teacup in soft focus off to its right and a subtly cooler rainy window with green plants out of focus behind it. Directional warm diffused light from left. One photorealistic image, quiet naturalistic cinematic art direction, filling the whole square frame with this single figurine, very sharp, cat about 75 percent of frame height. No added text, grids, people, brand, logos or labels.

## 声音与其他画面

[提示铃函数](hubCat.tsx)用正弦波、包络和延迟叠音在本机合成两个两秒的短铃，基频分别为 440 Hz 和 660 Hz，24 kHz，单声道，16 位 PCM。它们用来核验不同版本各自引用了哪一段音频，不含真人录音。

[茶铺四格](atelier.png)同由内置图像工具生成。画面工作说明为暖调茶铺、店中人物与空间、以实拍质感的四格构图供本机素材库分格展示，这句为内容概述。另沿用了前版的[茶馆](rain.png)与[婚礼分镜](storyboard.png)合成画面。界面通过 CSS 在缩略图内显示不同区域。示例设定中的使用范围用于本地功能测试。对外发行应选用已核准可分发的内容并核对必要标识。
## 冬季追加练习

[冬季红围巾原图](fixtures/glaze-red.png)由同一个内置工具以春季图为参考生成，保存在补充材料中。可与[冬季提示铃](fixtures/winter.wav)一起导入。声音通过 FFmpeg 的 aevalsrc 生成 784 Hz 基音、1568 Hz 泛音和延迟 1176 Hz 回声，2 秒，单声道，24 kHz，16 位 PCM，无人声。

Create a square photographic product still for the WINTER episode of an original teashop mascot, using the identical warm ivory handmade porcelain cat figurine from the reference. It is precisely the same ceramic miniature, ears and base fully visible. Keep the exact same cute face with black dot eyes, triangular tiny nose, three whiskers per side, brown glazed ear on the viewer's left only, signature crackle glaze, seated chubby body, shape of its front paws and short curling tail low on the viewer's right. Replace the green cloth entirely with a deep berry RED softly knitted winter scarf tucked once with tiny rib-knit stitches. The face and paws remain completely uncovered. Keep a square centered composition, rotate the figurine as a solid object only very slightly toward the viewer's left. A quiet early winter afternoon in a small, elegant wooden Chinese tea shop, warm amber side light and walnut counter. A softly blurred snow-covered plum branch outside a casement window, a tiny out of focus ceramic tea cup with soft steam in the distance, very restrained luminous background. The cat is completely sharp from ear to paw, rendered as tactile porcelain, about 78 percent of frame height. Understated high-end editorial product photography, single clean full-bleed 1:1 frame. No writing, lettering, logo, people, other animals, badge, graphics, grid or borders.
