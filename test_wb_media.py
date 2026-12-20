import io
import struct
import unittest
from unittest.mock import patch,MagicMock
import wb_media
import wildberries as wb
import test_wildberries


class Images(unittest.TestCase):
    def test_uzum_thumbnail_changes_to_same_asset_original(self):
        self.assertEqual(wb_media.original_url('https://images.uzum.uz/asset/t_product_540_high.jpg'),'https://images.uzum.uz/asset/original.jpg')
        for url in ['https://other.example/asset/t_product_540_high.jpg','https://images.uzum.uz.evil.test/x/t_product_540_high.jpg','https://images.uzum.uz:8443/x/t_product_540_high.jpg','https://images.uzum.uz/x/original.jpg']:
            self.assertEqual(wb_media.original_url(url),url)

    def test_dimensions_webp_png_jpeg(self):
        png=b'\x89PNG\r\n\x1a\n'+b'\0'*8+struct.pack('>II',1080,1440)
        webp=b'RIFF'+b'\0'*4+b'WEBPVP8X'+struct.pack('<I',10)+b'\0'*4+(1079).to_bytes(3,'little')+(1439).to_bytes(3,'little')
        jpeg=b'\xff\xd8\xff\xc0'+struct.pack('>H',7)+b'\x08'+struct.pack('>HH',1440,1080)
        for image in (png,webp,jpeg):self.assertEqual(wb_media.dimensions(image),(1080,1440))
        with self.assertRaises(ValueError):wb_media.dimensions(b'<html>Not an image</html>')

    def test_small_source_is_rejected_before_upload(self):
        png=b'\x89PNG\r\n\x1a\n'+b'\0'*8+struct.pack('>II',540,720)
        opener=MagicMock();opener.open.return_value=io.BytesIO(png)
        with patch.object(wb_media.urllib.request,'build_opener',return_value=opener),self.assertRaises(ValueError):
            wb_media.checked_images(['https://images.uzum.uz/asset/original.jpg'])

    def test_only_fixed_cdn_is_fetched(self):
        urls=['https://127.0.0.1/private.jpg','https://other.example/book.jpg']
        with patch.object(wb_media.urllib.request,'build_opener') as opener:
            self.assertEqual(wb_media.checked_images(urls),urls)
        opener.assert_not_called()


class Uploads(unittest.TestCase):
    def setUp(self):
        test_wildberries.WildberriesTests.setUp(self)
        state=wb.load();self.item=wb.build(self.product,state)
        state['history']=[{'id':'image-job','item':self.item,'state':'created','nmID':7,'photoCount':0,'priceConfirmed':False}]
        wb.store(state)

    def test_image_only_upload_never_writes_price(self):
        with patch.object(wb,'list_cards',return_value=[{'nmID':7,'vendorCode':'BOOK-42','photos':[]}]),patch.object(wb,'api',return_value={'error':False}) as api:
            wb.finish({'id':'image-job','confirm':True,'imagesOnly':True})
        self.assertEqual(api.call_count,1)
        self.assertEqual(api.call_args.args[1],'/content/v3/media/save')
        self.assertTrue(wb.load()['history'][0]['mediaAttempted'])
        self.assertFalse(wb.load()['history'][0].get('photosConfirmed'))

    def test_live_manual_photos_are_not_replaced(self):
        with patch.object(wb,'list_cards',return_value=[{'nmID':7,'vendorCode':'BOOK-42','photos':[{}]}]),patch.object(wb,'api') as api:
            wb.finish({'id':'image-job','confirm':True,'imagesOnly':True})
        api.assert_not_called()

    def test_auto_requires_explicit_opt_in_and_never_retries(self):
        with patch.object(wb,'finish') as send:wb.send_authorized_images()
        send.assert_not_called()
        state=wb.load();state['history'][0]['mediaAuthorized']=True;wb.store(state)
        with patch.object(wb,'finish',side_effect=wb.APIError()) as send:
            wb.send_authorized_images();wb.send_authorized_images()
        self.assertEqual(send.call_count,1)
        self.assertTrue(send.call_args.args[0]['imagesOnly'])

    def test_duplicate_history_cannot_repeat_same_card_upload(self):
        state=wb.load();state['history'].append(dict(state['history'][0],id='other',mediaAttempted=wb.now()));wb.store(state)
        with patch.object(wb,'api') as api,self.assertRaises(ValueError):wb.finish({'id':'image-job','confirm':True,'imagesOnly':True})
        api.assert_not_called()

    def test_missing_card_never_receives_images(self):
        with patch.object(wb,'list_cards',return_value=[]),patch.object(wb,'api') as api,self.assertRaises(ValueError):
            wb.finish({'id':'image-job','confirm':True,'imagesOnly':True})
        api.assert_not_called()
