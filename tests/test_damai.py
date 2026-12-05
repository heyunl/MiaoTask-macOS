"""Offline unit and integration tests for Damai ticket grabbing, calibration, and Web UI contracts.

All XML hierarchies, screenshots, serials, viewer names, and API keys are 100% synthetic.
"""
from __future__ import annotations

from datetime import datetime
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from PIL import Image, ImageDraw

from backend.app.damai.utils import calibrate, clock, pages, targets
from backend.app.damai.utils.adb_io import DamaiTransport, TapGovernor
from backend.app.damai.utils.config import (
    Choice,
    DamaiConfig,
    LlmConfig,
    OcrConfig,
    damai_config_from_options,
    validate_damai_options,
)
from backend.app.damai.utils.flow import Sprint, viewer_name_matches
from backend.app.damai.utils.hierarchy import (
    Box,
    has_selected_border,
    parse_xml,
    payment_options,
    split_rows,
    viewer_checkboxes,
)
from backend.app.damai.utils.locators import (
    CoordCache,
    LlmLocator,
    NativeLocator,
    OcrLocator,
    Snapshot,
    extract_point,
    text_matches,
)
from backend.app.damai.utils.pages import Page
from backend.core.device.instances import AppInstance
from backend.core.errors import Stopped
from backend.core.device.ocr import OCRResult
from backend.core.execution.run_control import RunControl
from backend.core.registry import default_registry
from backend.core.service.panel import Controller
from backend.core.storage.preferences import (
    preferences_path,
    read_activity_options,
    read_activity_secret,
    secrets_path,
)

DETAIL_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout">
    <node resource-id="cn.damai:id/id_project_count_sell_time" text="05月02日 20:00 开抢" bounds="[48,1950][520,2010]" class="android.widget.TextView" />
    <node resource-id="cn.damai:id/trade_project_detail_purchase_status_bar_container_fl" clickable="true" bounds="[437,2147][1053,2272]" class="android.widget.FrameLayout">
      <node text="立即预订" bounds="[640,2180][850,2240]" class="android.widget.TextView" />
    </node>
  </node>
</hierarchy>
"""

SKU_UNEXPANDED_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout">
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[58,420][520,560]" class="android.widget.LinearLayout">
      <node text="2026-05-01 周五 19:30" bounds="[80,460][490,520]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[560,420][1022,560]" class="android.widget.LinearLayout">
      <node text="2026-05-02 周六 19:30" bounds="[580,460][990,520]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/view_translucent" bounds="[0,2100][1080,2320]" class="android.view.View" />
  </node>
</hierarchy>
"""

SKU_EXPANDED_LIVE_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout">
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[58,420][520,560]" class="android.widget.LinearLayout">
      <node text="2026-05-01 周五 19:30" bounds="[80,460][490,520]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[560,420][1022,560]" class="android.widget.LinearLayout">
      <node text="2026-05-02 周六 19:30" bounds="[580,460][990,520]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/tv_price_name" text="票档" bounds="[58,640][200,700]" class="android.widget.TextView" />
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[58,740][520,880]" class="android.widget.LinearLayout">
      <node text="内场1580元" bounds="[90,780][420,840]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[560,740][1022,880]" class="android.widget.LinearLayout">
      <node text="看台580元" bounds="[590,780][900,840]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/ll_perform_item" clickable="true" bounds="[58,910][520,1050]" class="android.widget.LinearLayout">
      <node text="看台380元" bounds="[90,950][380,1010]" class="android.widget.TextView" />
      <node resource-id="cn.damai:id/tv_tag" text="缺货登记" bounds="[380,915][510,955]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_layout" clickable="true" bounds="[58,2150][540,2270]" class="android.widget.FrameLayout">
      <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_tv" text="一键下单" bounds="[210,2185][388,2235]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_right_action_layout" clickable="true" bounds="[540,2150][1022,2270]" class="android.widget.FrameLayout">
      <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_right_action_tv" text="去选座" bounds="[700,2185][862,2235]" class="android.widget.TextView" />
    </node>
  </node>
</hierarchy>
"""

SKU_EXPANDED_PRESALE_XML = SKU_EXPANDED_LIVE_XML.replace(
    """    <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_layout" clickable="true" bounds="[58,2150][540,2270]" class="android.widget.FrameLayout">
      <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_tv" text="一键下单" bounds="[210,2185][388,2235]" class="android.widget.TextView" />
    </node>
    <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_right_action_layout" clickable="true" bounds="[540,2150][1022,2270]" class="android.widget.FrameLayout">
      <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_right_action_tv" text="去选座" bounds="[700,2185][862,2235]" class="android.widget.TextView" />
    </node>
""",
    """    <node resource-id="cn.damai:id/btn_buy_view" clickable="true" bounds="[656,2153][1022,2273]" class="android.widget.FrameLayout">
      <node text="确定" bounds="[800,2185][880,2240]" class="android.widget.TextView" />
    </node>
""",
)

SKU_SEAT_ONLY_XML = SKU_EXPANDED_LIVE_XML.replace(
    """    <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_layout" clickable="true" bounds="[58,2150][540,2270]" class="android.widget.FrameLayout">
      <node resource-id="cn.damai:id/id_quick_seat_selection_bottom_left_action_tv" text="一键下单" bounds="[210,2185][388,2235]" class="android.widget.TextView" />
    </node>
""",
    '',
)

ORDER_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout">
    <node resource-id="cn.damai:id/order_activity_title" text="确认购买" bounds="[420,110][660,180]" class="android.widget.TextView" />
    <node bounds="[48,840][1032,940]" class="android.widget.RelativeLayout">
      <node resource-id="cn.damai:id/text_name" text="李*四" bounds="[80,865][260,915]" class="android.widget.TextView" />
      <node resource-id="cn.damai:id/checkbox" clickable="true" checked="true" bounds="[960,860][1020,920]" class="android.widget.CheckBox" />
    </node>
    <node bounds="[48,960][1032,1060]" class="android.widget.RelativeLayout">
      <node resource-id="cn.damai:id/text_name" text="张*三" bounds="[80,985][260,1035]" class="android.widget.TextView" />
      <node resource-id="cn.damai:id/checkbox" clickable="true" checked="false" bounds="[960,980][1020,1040]" class="android.widget.CheckBox" />
    </node>
    <node text="立即提交" clickable="true" bounds="[664,2154][1022,2274]" class="android.widget.TextView" />
  </node>
</hierarchy>
"""

def order_pay_xml(alipay_checked: bool, wechat_checked: bool) -> str:
    return ORDER_XML.replace(
        '    <node text="立即提交"',
        '    <node text="支付方式" bounds="[48,1300][300,1350]" class="android.widget.TextView" />\n'
        '    <node clickable="true" bounds="[48,1380][1032,1460]" class="android.widget.RelativeLayout">\n'
        '      <node text="支付宝" bounds="[120,1395][260,1445]" class="android.widget.TextView" />\n'
        f'      <node checkable="true" checked="{str(alipay_checked).lower()}" bounds="[960,1390][1020,1450]" class="android.widget.RadioButton" />\n'
        '    </node>\n'
        '    <node clickable="true" bounds="[48,1480][1032,1560]" class="android.widget.RelativeLayout">\n'
        '      <node text="微信" bounds="[120,1495][220,1545]" class="android.widget.TextView" />\n'
        f'      <node checkable="true" checked="{str(wechat_checked).lower()}" bounds="[960,1490][1020,1550]" class="android.widget.RadioButton" />\n'
        '    </node>\n'
        '    <node text="立即提交"', 1)


ORDER_SKELETON_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2340]" class="android.widget.FrameLayout">
    <node bounds="[420,110][660,180]" class="android.widget.TextView" text="确认购买" />
    <node bounds="[500,1100][580,1180]" class="android.widget.ProgressBar" />
  </node>
</hierarchy>
"""

VERIFY_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout">
    <node resource-id="baxia-punish" text="请拖动滑块完成验证" bounds="[120,900][960,1400]" class="android.view.View" />
  </node>
</hierarchy>
"""


def make_snap(xml: str, activity: str = '', image: Image.Image | None = None) -> Snapshot:
    root = parse_xml(xml)
    w, h = image.size if image is not None else (1080, 2400)
    return Snapshot(xml=xml, root=root, image=image, width=w, height=h, activity=activity)


class DamaiCoreTests(unittest.TestCase):
    def test_split_rows_two_column_order_and_sold_out_detection(self):
        root = parse_xml(SKU_EXPANDED_LIVE_XML)
        sessions, prices = split_rows(root)
        self.assertEqual([s.label for s in sessions], ['2026-05-01 周五 19:30', '2026-05-02 周六 19:30'])
        self.assertEqual([p.label for p in prices], ['内场1580元', '看台580元', '看台380元 缺货登记'])
        self.assertFalse(prices[0].sold_out)
        self.assertFalse(prices[1].sold_out)
        self.assertTrue(prices[2].sold_out)

    def test_live_sale_selected_border_pixel_detection(self):
        img = Image.new('RGB', (1080, 2400), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Unselected cell [58,420][520,560]: neutral gray border
        draw.rectangle([58, 420, 519, 559], outline=(225, 225, 225), width=4)
        # Selected cell [560,420][1022,560]: Damai live-sale orange-red border
        draw.rectangle([560, 420, 1021, 559], outline=(235, 88, 11), width=4)

        self.assertFalse(has_selected_border(img, Box(58, 420, 520, 560)))
        self.assertTrue(has_selected_border(img, Box(560, 420, 1022, 560)))

        sessions, _ = split_rows(parse_xml(SKU_EXPANDED_LIVE_XML), image=img)
        self.assertFalse(sessions[0].selected)
        self.assertTrue(sessions[1].selected)

    def test_page_state_machine_detection_covers_all_pages(self):
        self.assertEqual(pages.detect('cn.damai/.ProjectDetailActivity', parse_xml(DETAIL_XML)), Page.DETAIL)
        self.assertEqual(pages.detect('cn.damai/.NcovSkuActivity', parse_xml(SKU_EXPANDED_LIVE_XML)), Page.SKU)
        self.assertEqual(pages.detect('cn.damai/.ultron.view.activity.DmOrderActivity', parse_xml(ORDER_XML)), Page.ORDER)
        self.assertEqual(pages.detect('cn.damai/.seat.ui.TSeatActivity', None), Page.SEAT)
        self.assertEqual(pages.detect('cn.damai/com.alipay.sdk.app.H5PayActivity', None), Page.PAY)
        # Verify overlay takes priority even if SKU activity is underneath
        self.assertEqual(pages.detect('cn.damai/.NcovSkuActivity', parse_xml(VERIFY_XML)), Page.VERIFY)
        self.assertEqual(
            pages.detect('cn.damai/com.alibaba.wireless.security.open.middletier.fc.ui.ContainerActivity', None),
            Page.VERIFY,
        )

    def test_text_matches_and_native_locator_prevent_integer_collision_and_support_quick_order(self):
        self.assertTrue(text_matches('580', '看台580元'))
        self.assertFalse(text_matches('580', '内场1580元'))

        cfg_quick = DamaiConfig(session=Choice('05-02'), price=Choice('580'), order_mode='quick_order')
        tmap_quick = targets.build(cfg_quick)
        snap = make_snap(SKU_EXPANDED_LIVE_XML, 'cn.damai/.NcovSkuActivity')
        native = NativeLocator()

        self.assertEqual(native.locate(tmap_quick['session'], snap), (791, 490))
        # Must pick 看台580元 (791, 810), NOT 内场1580元 (289, 810)!
        self.assertEqual(native.locate(tmap_quick['price'], snap), (791, 810))
        # Must pick 一键下单 (299, 2210) in quick_order mode!
        self.assertEqual(native.locate(tmap_quick['confirm'], snap), (299, 2210))

        cfg_seat = DamaiConfig(session=Choice('05-02'), price=Choice('580'), order_mode='seat_map')
        tmap_seat = targets.build(cfg_seat)
        self.assertEqual(native.locate(tmap_seat['confirm'], snap), (781, 2210))

        order_snap = make_snap(ORDER_XML, 'cn.damai/.ultron.view.activity.DmOrderActivity')
        self.assertEqual(native.locate(tmap_quick['submit'], order_snap), (843, 2214))

    def test_buy_bar_accepts_presale_and_seat_labels_via_native_and_ocr(self):
        buy_bar = targets.build(DamaiConfig())['buy_bar']
        native = NativeLocator()
        for label in ('预约抢票', '即将开抢', '选座购票'):
            xml = (
                "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation=\"0\">"
                "<node text=\"\" resource-id=\"\" clickable=\"false\" bounds=\"[0,0][1080,2400]\">"
                f"<node text=\"{label}\" resource-id=\"\" clickable=\"true\" bounds=\"[600,2150][1040,2270]\" />"
                "</node></hierarchy>"
            )
            snap = make_snap(xml, 'cn.damai/.ProjectDetailActivity')
            self.assertEqual(native.locate(buy_bar, snap), (820, 2210), label)

            def fake_engine(strip_img, language_correction=False, label=label):
                poly = ((640, 600), (800, 600), (800, 640), (640, 640))
                return OCRResult((poly,), (label,), (0.95,), 0.01)

            img = Image.new('RGB', (1080, 700), (255, 255, 255))
            ocr_snap = Snapshot(xml='', root=None, image=img, width=1080, height=700, activity='')
            locator = OcrLocator(OcrConfig(enabled=True, min_conf=0.3), engine=fake_engine)
            self.assertEqual(locator.locate(buy_bar, ocr_snap), (720, 620), label)

    def test_ocr_locator_strips_and_snaps_to_row_center(self):
        img = Image.new('RGB', (1080, 1200), (255, 255, 255))

        def fake_engine(strip_img, language_correction=False):
            # Emit a text hit inside the second price row [560,740][1022,880] on the second strip (top=550)
            if strip_img.size[1] == 650:
                poly = ((600, 240), (760, 240), (760, 280), (600, 280))  # global y = 550 + 260 = 810
                return OCRResult((poly,), ('看台580元',), (0.95,), 0.01)
            return OCRResult((), (), (), 0.01)

        locator = OcrLocator(OcrConfig(enabled=True, min_conf=0.3), engine=fake_engine)
        snap = make_snap(SKU_EXPANDED_LIVE_XML, 'cn.damai/.NcovSkuActivity', image=img)
        tmap = targets.build(DamaiConfig(price=Choice('580')))
        self.assertEqual(locator.locate(tmap['price'], snap), (791, 810))

    def test_llm_extract_point_and_gemini_rejection(self):
        self.assertEqual(extract_point('{"found": true, "x": 299, "y": 2210, "reason": "ok"}'), (299, 2210))
        self.assertIsNone(extract_point('{"found": false, "reason": "absent"}'))
        with self.assertRaisesRegex(ValueError, '偏差超过 300px'):
            LlmLocator(LlmConfig(enabled=True, base_url='https://example.invalid', api_key='sk-test', model='gemini-2.5-pro'))
        with self.assertRaisesRegex(ValueError, '偏差超过 300px'):
            validate_damai_options({'llm_enabled': True, 'llm_model': 'gemini-2.5-flash'})

    def test_arbitration_and_coord_cache_signature_invalidation(self):
        t580 = targets.build(DamaiConfig(price=Choice('580')))['price']
        t1580 = targets.build(DamaiConfig(price=Choice('1580')))['price']
        v = calibrate.decide(t580, {'native': (790, 810), 'ocr': (794, 812), 'llm': (200, 200)}, tol=45)
        self.assertEqual(v.status, 'agree')
        self.assertEqual(v.point, (792, 811))

        with tempfile.TemporaryDirectory() as tmp:
            cache = CoordCache(Path(tmp) / 'coords.json')
            cache.set('price', (792, 811), source='agree', target=t580, screen_size=(1080, 2400))
            cache.save()
            reloaded = CoordCache(Path(tmp) / 'coords.json')
            self.assertEqual(reloaded.get('price', target=t580, width=1080, height=2400), (792, 811))
            # Changing price keyword invalidates stale cached point!
            self.assertIsNone(reloaded.get('price', target=t1580, width=1080, height=2400))
            self.assertTrue(reloaded.entry_info(t1580)['stale'])

    def test_coord_profiles_save_list_import_delete_and_option_validation(self):
        from backend.app.damai.utils import profiles

        self.assertEqual(validate_damai_options({})['coord_profile'], '')
        self.assertEqual(validate_damai_options({'coord_profile': 'empty'})['coord_profile'], 'empty')
        self.assertEqual(validate_damai_options({'coord_profile': 'profile-3'})['coord_profile'], 'profile-3')
        self.assertEqual(damai_config_from_options({'coord_profile': 'empty'}).coord_profile, 'empty')
        with self.assertRaisesRegex(ValueError, '坐标档案'):
            validate_damai_options({'coord_profile': '../etc'})
        with self.assertRaisesRegex(ValueError, '未知的大麦抢票配置项'):
            validate_damai_options({'coords_file': 'x'})

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'MIAO_DATA_DIR': tmp}):
            t_price = targets.build(DamaiConfig())['price']
            device_a = Mock(identity_serial='SYNTH-USBA', serial='SYNTH-USBA', model='Pixel A', device_model='')
            cache_a = CoordCache(Path(tmp) / 'coords_a.json')
            cache_a.set('price', (491, 1229), source='single', target=t_price, screen_size=(1080, 2400))
            with self.assertRaisesRegex(ValueError, '为空'):
                profiles.save_profile(device_a, CoordCache(Path(tmp) / 'empty.json'))

            meta1 = profiles.save_profile(device_a, cache_a)
            self.assertEqual(meta1['id'], 'profile-1')
            self.assertEqual(meta1['device_serial'], 'SYNTH-USBA')
            self.assertEqual(meta1['target_count'], 1)
            device_b = Mock(identity_serial='SYNTH-USBB', serial='SYNTH-USBB', model='Pixel B', device_model='')
            cache_b = CoordCache(Path(tmp) / 'coords_b.json')
            cache_b.set('price', (100, 200), source='single', target=t_price, screen_size=(1080, 2400))
            meta2 = profiles.save_profile(device_b, cache_b)
            self.assertEqual(meta2['id'], 'profile-2')

            listing = profiles.list_profiles()
            self.assertEqual([p['id'] for p in listing], ['profile-1', 'profile-2'])
            self.assertEqual(listing[0]['label'], '设备坐标信息-1')

            imported = CoordCache(Path(tmp) / 'coords_c.json')
            self.assertEqual(imported.load_entries(profiles.load_profile('profile-1')), 1)
            self.assertEqual(imported.get('price', target=t_price, width=1080, height=2400), (491, 1229))

            with self.assertRaisesRegex(ValueError, '无效'):
                profiles.load_profile('profile-1/escape')
            with self.assertRaisesRegex(ValueError, '不存在'):
                profiles.load_profile('profile-99')
            profiles.delete_profile('profile-2')
            self.assertEqual([p['id'] for p in profiles.list_profiles()], ['profile-1'])

    def test_bundled_device_profile_seeds_into_runtime_once_and_matches_serial(self):
        from backend.app.damai.utils import profiles

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'MIAO_DATA_DIR': tmp}):
            bundled = Path(tmp) / 'bundled'
            bundled.mkdir()
            (bundled / 'SYNTH-USBA.json').write_text(json.dumps({
                'device_serial': 'SYNTH-USBA',
                'device_model': 'Pixel A',
                'screen_size': [1080, 2340],
                'saved_at': '2026-01-01T00:00:00+08:00',
                'entries': {'buy_bar': {'point': [746, 2208], 'screen_size': [1080, 2340]}},
            }), encoding='utf-8')
            with patch.object(profiles, 'BUNDLED_DIR', bundled):
                device_a = Mock(identity_serial='SYNTH-USBA', serial='SYNTH-USBA')
                self.assertEqual(profiles.seed_bundled(device_a), 'profile-1')
                # 已播种过同设备内置档案 → 不重复
                self.assertIsNone(profiles.seed_bundled(device_a))
                # 其他设备序列号不匹配 → 不播种
                device_b = Mock(identity_serial='SYNTH-USBB', serial='SYNTH-USBB')
                self.assertIsNone(profiles.seed_bundled(device_b))

            listing = profiles.list_profiles()
            self.assertEqual(len(listing), 1)
            self.assertEqual(listing[0]['device_serial'], 'SYNTH-USBA')
            self.assertEqual(profiles.load_profile('profile-1')['buy_bar']['point'], [746, 2208])

    def test_step_by_step_live_sku_calibration_taps_session_to_reveal_prices(self):
        img = Image.new('RGB', (1080, 2400), (255, 255, 255))
        taps: list[tuple[int, int]] = []
        stage = {'expanded': False}

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(
            SKU_EXPANDED_LIVE_XML if stage['expanded'] else SKU_UNEXPANDED_XML,
            'cn.damai/.NcovSkuActivity',
            image=img if need_image else None,
        )

        def record_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            stage['expanded'] = True

        transport.tap.side_effect = record_tap
        transport.wait.side_effect = lambda s: None

        cfg = DamaiConfig(
            session=Choice('05-02'),
            price=Choice('580'),
            order_mode='quick_order',
            auto_select_session_on_calibrate=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache = CoordCache(Path(tmp) / 'coords.json')
            empty_ocr = lambda strip_img, language_correction=False: OCRResult((), (), (), 0.0)
            page, verdicts, _ = calibrate.calibrate_live(transport, cfg, cache, ocr_engine=empty_ocr)
            self.assertEqual(page, Page.SKU)
            self.assertEqual(taps, [(791, 490)])
            by_name = {v.target: v.point for v in verdicts}
            self.assertEqual(by_name['session'], (791, 490))
            self.assertEqual(by_name['price'], (791, 810))
            self.assertEqual(by_name['confirm'], (299, 2210))

    def test_sprint_full_live_path_presale_relocation_viewer_check_and_verify_resume(self):
        self.assertTrue(viewer_name_matches('张三', '张*三'))
        self.assertTrue(viewer_name_matches('李四', '李*四'))
        self.assertFalse(viewer_name_matches('王五', '张*三'))

        state = {'step': 'detail'}
        taps: list[tuple[int, int]] = []

        def fake_snapshot(need_image=False):
            step = state['step']
            if step == 'detail':
                return make_snap(DETAIL_XML, 'cn.damai/.ProjectDetailActivity')
            if step == 'sku_unexpanded':
                return make_snap(SKU_UNEXPANDED_XML, 'cn.damai/.NcovSkuActivity')
            if step == 'sku_expanded':
                return make_snap(SKU_EXPANDED_LIVE_XML, 'cn.damai/.NcovSkuActivity')
            if step == 'verify':
                state['step'] = 'order'
                return make_snap(VERIFY_XML, 'cn.damai/com.alibaba.wireless.security.open.middletier.fc.ui.ContainerActivity')
            if step == 'order':
                return make_snap(ORDER_XML, 'cn.damai/.ultron.view.activity.DmOrderActivity')
            return make_snap('', 'cn.damai/com.alipay.sdk.app.H5PayActivity')

        def fake_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            if pt == (745, 2209):
                state['step'] = 'sku_unexpanded'
            elif pt == (791, 490):
                state['step'] = 'sku_expanded'
            elif pt == (299, 2210):
                # Simulate Baxia slider appearing right after 一键下单!
                state['step'] = 'verify'
            elif pt == (843, 2214):
                state['step'] = 'pay'

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = fake_snapshot
        transport.tap.side_effect = fake_tap
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None

        cfg = DamaiConfig(
            session=Choice('05-02'),
            price=Choice('580'),
            order_mode='quick_order',
            viewer_count=2,
            viewer_names=('李四', '张三'),
            submit_order=True,
            jitter_ms=(0, 0),
            auto_resume_verify=True,
            verify_wait_s=5.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache = CoordCache(Path(tmp) / 'coords.json')
            # Seed stale presale confirm button (839, 2213) -> Sprint must auto-relocate to 一键下单 (299, 2210)!
            tmap = targets.build(cfg)
            cache.set('confirm', (839, 2213), source='single', target=tmap['confirm'], screen_size=(1080, 2400))
            with patch('backend.core.service.notify.notify_security_attention') as mock_notify:
                sprint = Sprint(transport, cfg, cache)
                result = sprint.run()
                self.assertEqual(result.status, 'submitted')
                self.assertEqual(result.page, Page.PAY)
                mock_notify.assert_called_once()

            # Verify tap sequence:
            # 1. Detail buy_bar (745, 2209)
            # 2. SKU session 05-02 (791, 490)
            # 3. SKU price 580 (791, 810)
            # 4. SKU live 一键下单 (299, 2210) -- NOT stale (839, 2213)!
            # 5. Order unchecked 张*三 checkbox (990, 1010) -- already-checked 李*四 (990, 890) NEVER tapped!
            # 6. Order 立即提交 (843, 2214)
            self.assertEqual(
                taps,
                [(745, 2209), (791, 490), (791, 810), (299, 2210), (990, 1010), (843, 2214)],
            )

    def test_tap_governor_enforces_sliding_window_rate_limit(self):
        clock_val = [100.0]
        slept: list[float] = []
        gov = TapGovernor(max_taps=5, window_s=1.5)
        for _ in range(5):
            w = gov.throttle(now_fn=lambda: clock_val[0], wait_fn=lambda d: slept.append(d))
            self.assertEqual(w, 0.0)
            clock_val[0] += 0.1
        # 6th tap at t=100.5s must sleep until 100.0 + 1.51 = 101.51s (~1.01s)
        def advance(d):
            slept.append(round(d, 3))
            clock_val[0] += d

        waited = gov.throttle(now_fn=lambda: clock_val[0], wait_fn=advance)
        self.assertGreaterEqual(waited, 1.0)
        self.assertEqual(len(slept), 1)

    def test_payment_options_read_radio_state_and_pixel_fallback(self):
        options = {o.method: o for o in payment_options(parse_xml(order_pay_xml(True, False)))}
        self.assertTrue(options['alipay'].checked)
        self.assertFalse(options['wechat'].checked)
        self.assertEqual(options['wechat'].box.center, (540, 1520))
        self.assertEqual(payment_options(parse_xml(ORDER_XML)), [])
        image_xml = order_pay_xml(False, False).replace('checkable="true" checked="false" ', '').replace('RadioButton', 'ImageView')
        image = Image.new('RGB', (1080, 2400), (255, 255, 255))
        ImageDraw.Draw(image).ellipse((965, 1395, 1015, 1445), fill=(255, 90, 20))
        ImageDraw.Draw(image).ellipse((965, 1495, 1015, 1545), outline=(200, 200, 200), width=3)
        options = {o.method: o for o in payment_options(parse_xml(image_xml), image)}
        self.assertTrue(options['alipay'].checked)
        self.assertFalse(options['wechat'].checked)
        self.assertIsNone(payment_options(parse_xml(image_xml))[0].checked)

    def test_order_selects_configured_payment_before_auto_submit(self):
        state = {'xml': order_pay_xml(True, False), 'activity': 'cn.damai/.ultron.view.activity.DmOrderActivity'}
        taps: list[tuple[int, int]] = []

        def fake_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            if pt == (540, 1520):
                state['xml'] = order_pay_xml(False, True)
            elif pt == (843, 2214):
                state['activity'] = 'com.tencent.mm/.plugin.wallet_index.ui.OrderHandlerUI'
                state['xml'] = '<hierarchy><node bounds="[0,0][1080,2400]" /></hierarchy>'

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(state['xml'], state['activity'])
        transport.tap.side_effect = fake_tap
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None
        cfg = DamaiConfig(session=Choice('05-02'), price=Choice('580'), viewer_count=1, submit_order=True,
                          payment_method='wechat', jitter_ms=(0, 0))
        with tempfile.TemporaryDirectory() as tmp:
            sprint = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'))
            result = sprint._handle_order(transport.snapshot(), 1)
        self.assertEqual(taps, [(540, 1520), (843, 2214)])
        self.assertEqual((result.status, result.page), ('submitted', Page.PAY))

    def test_order_skeleton_page_waits_for_render_then_submits(self):
        # DmOrderActivity 焦点先于内容渲染：骨架屏阶段有界等待，就绪后正常勾选观演人并提交
        state = {'xmls': [ORDER_SKELETON_XML, ORDER_SKELETON_XML, ORDER_XML],
                 'activity': 'cn.damai/.ultron.view.activity.DmOrderActivity'}
        taps: list[tuple[int, int]] = []

        def fake_snap(need_image=False):
            xml = state['xmls'].pop(0) if len(state['xmls']) > 1 else state['xmls'][0]
            return make_snap(xml, state['activity'])

        def fake_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            if pt == (843, 2214):
                state['activity'] = 'cn.damai/cn.damai.h5pay.H5PayActivity'
                state['xmls'] = ['<hierarchy><node bounds="[0,0][1080,2340]" /></hierarchy>']

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = fake_snap
        transport.tap.side_effect = fake_tap
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None
        cfg = DamaiConfig(viewer_count=2, submit_order=True, payment_method='keep',
                          jitter_ms=(0, 0), page_timeout_s=2.0)
        with tempfile.TemporaryDirectory() as tmp:
            result = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'))._handle_order(fake_snap(), 1)
        self.assertEqual(taps, [(990, 1010), (843, 2214)])
        self.assertEqual((result.status, result.page), ('submitted', Page.PAY))

    def test_order_skeleton_persistent_bounded_then_needs_attention(self):
        # 内容始终不渲染：等待与重试都有界，不挂死，最终提示人工处理
        state = {'activity': 'cn.damai/.ultron.view.activity.DmOrderActivity'}
        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(ORDER_SKELETON_XML, state['activity'])
        transport.tap.side_effect = lambda pt, jitter_ms=(0, 0): None
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None
        cfg = DamaiConfig(viewer_count=1, submit_order=True, payment_method='keep',
                          jitter_ms=(0, 0), page_timeout_s=0.5)
        with tempfile.TemporaryDirectory() as tmp:
            sprint = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'))
            with self.assertRaisesRegex(Exception, '立即提交'):
                sprint._handle_order(transport.snapshot(), 1)

    def test_order_keeps_payment_when_already_selected_or_set_to_keep(self):
        for method in ('alipay', 'keep'):
            transport, taps = self._quick_sprint_transport(order_pay_xml(True, False))
            transport.snapshot.side_effect = lambda need_image=False: make_snap(
                order_pay_xml(True, False), 'cn.damai/.ultron.view.activity.DmOrderActivity')
            cfg = DamaiConfig(viewer_count=1, payment_method=method, jitter_ms=(0, 0))
            with tempfile.TemporaryDirectory() as tmp:
                result = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'))._handle_order(transport.snapshot(), 1)
            self.assertEqual(taps, [], method)
            self.assertEqual(result.status, 'order_ready')

    def test_payment_method_option_validation_and_wechat_cashier_page(self):
        self.assertEqual(validate_damai_options({})['payment_method'], 'keep')
        self.assertEqual(damai_config_from_options({'payment_method': 'wechat'}).payment_method, 'wechat')
        with self.assertRaises(ValueError):
            validate_damai_options({'payment_method': 'cash'})
        self.assertEqual(pages.detect('com.tencent.mm/.plugin.wallet_index.ui.OrderHandlerUI', None), Page.PAY)

    def _quick_sprint_transport(self, live_xml):
        taps: list[tuple[int, int]] = []
        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(live_xml, 'cn.damai/.NcovSkuActivity')
        transport.tap.side_effect = lambda pt, jitter_ms=(0, 0): taps.append(pt)
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None
        return transport, taps

    def test_quick_order_refreshes_presale_bar_and_never_taps_seat_map_in_its_place(self):
        self.assertTrue(SKU_EXPANDED_PRESALE_XML != SKU_EXPANDED_LIVE_XML)
        cfg = DamaiConfig(session=Choice('05-02'), price=Choice('580'), order_mode='quick_order', jitter_ms=(0, 0))
        transport, taps = self._quick_sprint_transport(SKU_EXPANDED_LIVE_XML)
        stale = make_snap(SKU_EXPANDED_PRESALE_XML, 'cn.damai/.NcovSkuActivity')
        with tempfile.TemporaryDirectory() as tmp:
            sprint = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'))
            sprint._step_sku(stale, attempt=2)
        # Presale「确定」(839, 2213) sits where live「去选座」appears after the price tap.
        self.assertEqual(taps, [(791, 810), (299, 2210)])

    def test_quick_order_rejects_cached_confirm_landing_on_seat_map_button(self):
        cfg = DamaiConfig(session=Choice('05-02'), price=Choice('580'), order_mode='quick_order', jitter_ms=(0, 0))
        transport, taps = self._quick_sprint_transport(SKU_SEAT_ONLY_XML)
        logs: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            cache = CoordCache(Path(tmp) / 'coords.json')
            tmap = targets.build(cfg)
            cache.set('confirm', (839, 2213), source='single', target=tmap['confirm'], screen_size=(1080, 2400))
            sprint = Sprint(transport, cfg, cache, log_fn=lambda level, msg: logs.append((level, msg)))
            sprint._step_sku(make_snap(SKU_SEAT_ONLY_XML, 'cn.damai/.NcovSkuActivity'), attempt=2)
        self.assertEqual(taps, [(791, 810)])
        self.assertTrue(any('只有「去选座」' in msg for level, msg in logs if level == 'WARNING'))

        seat_cfg = DamaiConfig(session=Choice('05-02'), price=Choice('580'), order_mode='seat_map', jitter_ms=(0, 0))
        transport, taps = self._quick_sprint_transport(SKU_SEAT_ONLY_XML)
        with tempfile.TemporaryDirectory() as tmp:
            sprint = Sprint(transport, seat_cfg, CoordCache(Path(tmp) / 'coords.json'))
            sprint._step_sku(make_snap(SKU_SEAT_ONLY_XML, 'cn.damai/.NcovSkuActivity'), attempt=2)
        self.assertEqual(taps, [(791, 810), (781, 2210)])

    def test_burst_chain_fires_cached_coordinates_and_reaches_pay(self):
        state = {'xml': DETAIL_XML, 'activity': 'cn.damai/.ProjectDetailActivity'}
        taps: list[tuple[int, int]] = []
        bursts: list[list[tuple[int, int]]] = []

        def fake_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            if pt == (843, 2214):
                state['xml'] = '<hierarchy><node bounds="[0,0][1080,2400]" /></hierarchy>'
                state['activity'] = 'cn.damai/com.alipay.sdk.app.H5PayActivity'

        def fake_burst(pts, gap_ms=0):
            bursts.append(list(pts))
            state['xml'] = ORDER_XML
            state['activity'] = 'cn.damai/.ultron.view.activity.DmOrderActivity'

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(state['xml'], state['activity'])
        transport.tap.side_effect = fake_tap
        transport.tap_burst.side_effect = fake_burst
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None

        cfg = DamaiConfig(
            session=Choice('05-02'), price=Choice('580'), order_mode='quick_order',
            viewer_count=2, submit_order=True, jitter_ms=(0, 0),
            burst_clicks=True, burst_sheet_ms=450, burst_order_ms=900,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache = CoordCache(Path(tmp) / 'coords.json')
            tmap = targets.build(cfg)
            for name, pt in [
                ('buy_bar', (745, 2209)), ('session', (791, 490)), ('price', (791, 810)),
                ('confirm', (299, 2210)), ('submit', (843, 2214)),
            ]:
                cache.set(name, pt, source='single', target=tmap[name], screen_size=(1080, 2400))
            result = Sprint(transport, cfg, cache).run()
            self.assertEqual(result.status, 'submitted')
            self.assertEqual(result.page, Page.PAY)

        # buy_bar 单发 → 同页三连点一条命令 → 订单页观演人 + 立即提交
        self.assertEqual(taps, [(745, 2209), (990, 1010), (843, 2214)])
        self.assertEqual(bursts, [[(791, 490), (791, 810), (299, 2210)]])

    def test_burst_chain_falls_back_to_normal_flow_without_cached_coords(self):
        state = {'xml': DETAIL_XML, 'activity': 'cn.damai/.ProjectDetailActivity'}
        taps: list[tuple[int, int]] = []
        logs: list[tuple[str, str]] = []

        def fake_tap(pt, jitter_ms=(0, 0)):
            taps.append(pt)
            if pt == (745, 2209):
                state['xml'] = SKU_EXPANDED_LIVE_XML
                state['activity'] = 'cn.damai/.NcovSkuActivity'
            elif pt == (299, 2210):
                state['xml'] = ORDER_XML
                state['activity'] = 'cn.damai/.ultron.view.activity.DmOrderActivity'
            elif pt == (843, 2214):
                state['xml'] = '<hierarchy><node bounds="[0,0][1080,2400]" /></hierarchy>'
                state['activity'] = 'cn.damai/com.alipay.sdk.app.H5PayActivity'

        transport = Mock(spec=DamaiTransport)
        transport.snapshot.side_effect = lambda need_image=False: make_snap(state['xml'], state['activity'])
        transport.tap.side_effect = fake_tap
        transport.wait.side_effect = lambda s: None
        transport.check.side_effect = lambda: None

        cfg = DamaiConfig(
            session=Choice('05-02'), price=Choice('580'), order_mode='quick_order',
            viewer_count=2, submit_order=True, jitter_ms=(0, 0), burst_clicks=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            sprint = Sprint(transport, cfg, CoordCache(Path(tmp) / 'coords.json'),
                            log_fn=lambda level, msg: logs.append((level, msg)))
            result = sprint.run()
            self.assertEqual(result.status, 'submitted')
            transport.tap_burst.assert_not_called()

        self.assertTrue(any('缺少缓存坐标' in msg for level, msg in logs if level == 'WARNING'))
        # SKU 页已是展开态（目标场次已选中），回退路径只点票档与下单
        self.assertEqual(
            taps,
            [(745, 2209), (791, 810), (299, 2210), (990, 1010), (843, 2214)],
        )

    def test_transport_tap_burst_batches_same_page_taps_in_one_adb_shell(self):
        calls = []

        def fake_adb(args, timeout=6.0, binary_output=False):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout='', stderr='')

        dev = Mock()
        dev.serial = 'SYNTHETICUSB01'
        dev.raw = None
        transport = DamaiTransport(dev, adb_runner=fake_adb)
        transport.tap_burst([(791, 490), (791, 810), (299, 2210)])
        self.assertEqual(
            calls,
            [('shell', 'input tap 791 490 ; input tap 791 810 ; input tap 299 2210')],
        )

    def test_server_clock_prefers_taobao_timestamp_and_falls_back_to_damai(self):
        calls: list[str] = []

        def fetch_ok(url, timeout_s):
            calls.append(url)
            return {'ret': ['SUCCESS::接口调用成功'], 'data': {'t': str(int(clock.time.time() * 1000) + 1500)}}

        sync = clock.sync_server_clock(samples=3, fetch=fetch_ok)
        self.assertEqual(sync.source, 'api.m.taobao.com')
        self.assertEqual(calls, [clock.TAOBAO_TS_URL] * 3)
        self.assertAlmostEqual(sync.offset_ms, 1500, delta=200)
        self.assertAlmostEqual(sync.server_ms - sync.local_ms, sync.offset_ms, places=2)
        self.assertEqual(set(sync.to_dict()), {'offset_ms', 'rtt_ms', 'source', 'samples', 'synced_at_ms', 'server_ms'})

        def fetch_fallback(url, timeout_s):
            if url == clock.TAOBAO_TS_URL:
                raise OSError('dns failure')
            if len(calls) % 2:
                calls.append(url)
                return {'data': {}}
            calls.append(url)
            return {'data': {'t': str(int(clock.time.time() * 1000) - 800)}}

        calls.clear()
        sync = clock.sync_server_clock(samples=4, fetch=fetch_fallback)
        self.assertEqual(sync.source, 'mtop.damai.cn')
        self.assertEqual(sync.samples, 2)
        self.assertAlmostEqual(sync.offset_ms, -800, delta=200)

        stop = RunControl()
        stop.stop()
        calls.clear()
        with self.assertRaises(Stopped):
            clock.sync_server_clock(samples=3, fetch=fetch_ok, check=stop.check)
        self.assertEqual(calls, [])

        with self.assertRaisesRegex(RuntimeError, 'api.m.taobao.com / mtop.damai.cn'):
            clock.sync_server_clock(samples=1, fetch=lambda url, timeout_s: (_ for _ in ()).throw(OSError('offline')))
        self.assertEqual(clock.format_ms(datetime(2026, 5, 2, 20, 0, 0, 123000).timestamp() * 1000), '2026-05-02 20:00:00.123')

    def test_clock_parsers_and_stop_interrupt(self):
        ref = datetime(2026, 4, 28, 12, 0, 0)
        self.assertEqual(clock.parse_sell_time('05月02日 20:00 开抢', now=ref), datetime(2026, 5, 2, 20, 0, 0))
        self.assertEqual(clock.parse_sell_time('明天 15:18 开抢', now=ref), datetime(2026, 4, 29, 15, 18, 0))
        self.assertEqual(clock.parse_config_time('20:00:00', now=ref), datetime(2026, 4, 28, 20, 0, 0))

        ctrl = RunControl()
        ctrl.stop()
        from backend.core.errors import Stopped
        with self.assertRaises(Stopped):
            clock.wait_until((clock.time.time() + 10.0) * 1000, 0.0, control=ctrl)

    def test_transport_tap_uses_adb_shell_input_tap_and_dump_fallback(self):
        calls = []

        def fake_adb(args, timeout=6.0, binary_output=False):
            calls.append(args)
            if args[:2] == ('exec-out', 'cat'):
                return subprocess.CompletedProcess(args, 0, stdout=DETAIL_XML, stderr='')
            return subprocess.CompletedProcess(args, 0, stdout='', stderr='')

        dev = Mock()
        dev.serial = 'SYNTHETICUSB01'
        dev.raw = None
        transport = DamaiTransport(dev, adb_runner=fake_adb)
        transport.tap((300, 2200), jitter_ms=(0, 0))
        self.assertEqual(calls[0], ('shell', 'input', 'tap', '300', '2200'))
        xml = transport.dump_xml()
        self.assertIn('trade_project_detail_purchase_status_bar_container_fl', xml)

    def test_transport_dump_prefers_adapter_u2_device_over_adb_fallback(self):
        calls = []

        def fake_adb(args, timeout=6.0, binary_output=False):
            calls.append(args)
            return subprocess.CompletedProcess(args, 137, stdout='', stderr='Killed')

        u2 = Mock()
        u2.dump_hierarchy.return_value = DETAIL_XML
        dev = Mock(spec=['serial', 'device'])
        dev.serial = 'SYNTHETICUSB01'
        dev.device = u2
        transport = DamaiTransport(dev, adb_runner=fake_adb)
        xml = transport.dump_xml()
        self.assertIn('trade_project_detail_purchase_status_bar_container_fl', xml)
        u2.dump_hierarchy.assert_called_once_with(compressed=False)
        self.assertEqual(calls, [])


class DamaiPanelAndSecretIsolationTests(unittest.TestCase):

    def test_registry_discovers_damai_and_secrets_never_leak_into_state_or_diagnostics(self):
        registry = default_registry()
        reg = registry.get('damai', 'ticket_grab')
        self.assertEqual(reg.app.label, '大麦')
        self.assertEqual(reg.activity.label, '定时抢票与坐标校准')

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'MIAO_DATA_DIR': tmp}):
            with patch('backend.core.service.panel.data_dir', return_value=Path(tmp)):
                ctrl = Controller(registry=registry, app='damai', activity='ticket_grab', persist_preferences=True)
                secret_marker = 'sk-ant-synthetic-secret-99887766'

                ctrl.dispatch(
                    'configure',
                    {
                        'app': 'damai',
                        'activity': 'ticket_grab',
                        'config': {
                            'activity_options': {
                                'session_text': '2026-05-02',
                                'price_text': '580',
                                'lead_ms': 95,
                                'order_mode': 'quick_order',
                                'submit_order': True,
                            }
                        },
                        'activity_secrets': {'llm_api_key': secret_marker},
                    },
                )

                snap = ctrl.snapshot()
                serialized_state = json.dumps(snap, ensure_ascii=False)
                self.assertNotIn(secret_marker, serialized_state)
                self.assertTrue(snap['activity_state']['has_llm_key'])
                self.assertEqual(snap['config']['activity_options']['price_text'], '580')
                self.assertEqual(read_activity_options('damai', 'ticket_grab')['lead_ms'], 95)
                self.assertEqual(read_activity_secret('damai', 'llm_api_key'), secret_marker)
                self.assertNotIn(secret_marker, preferences_path().read_text(encoding='utf-8'))
                self.assertTrue(secrets_path().is_file())

                # Reject broken Gemini vision models synchronously in dispatch
                with self.assertRaisesRegex(ValueError, '偏差超过 300px'):
                    ctrl.dispatch(
                        'configure',
                        {
                            'app': 'damai',
                            'activity': 'ticket_grab',
                            'config': {'activity_options': {'llm_enabled': True, 'llm_model': 'gemini-2.5-pro'}},
                        },
                    )

                # Offline clear_cache action works without device connected
                ctrl.dispatch('activity_action', {'app': 'damai', 'activity': 'ticket_grab', 'name': 'clear_cache'})
                ctrl.thread.join(3)
                self.assertEqual(ctrl.snapshot()['status'], 'disconnected')

                # Connect synthetic device and verify diagnostics zip never contains secret_marker
                fake_dev = Mock()
                fake_dev.device_type = 'uiautomator2'
                fake_dev.serial = 'SYNTHETICUSB01'
                fake_dev.identity_serial = 'SYNTHETICUSB01'
                inst = AppInstance('cn.damai', 0, '大麦')
                fake_dev.app_instances = [inst]
                fake_dev.selected_instance = inst
                fake_dev.screenshot.return_value = Image.new('RGB', (108, 240), (255, 255, 255))
                ctrl.device = fake_dev
                ctrl.update(connected=True, app_instances=[inst.to_dict()], selected_instance=inst.id)

                diag_bytes = ctrl.diagnostics()
                with zipfile.ZipFile(io.BytesIO(diag_bytes)) as zf:
                    for name in zf.namelist():
                        self.assertNotIn(secret_marker.encode('utf-8'), zf.read(name), name)


if __name__ == '__main__':
    unittest.main()
