"""Reference RPC interchange, generated offline from one synthetic landscape."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rasterio.shutil import copy as raster_copy

from bank.ortho_model import BAD_GEOMETRY, Model
from bank.rpc_text import LIMIT, parse
from bank.safety import open_tiff
from test_ortho_model import make_scene


class RPCTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.raw, cls.dem, cls.text = make_scene(folder/"plain", embedded=False)
        cls.embedded, _, _ = make_scene(folder/"embedded")
        # Exercise actual GDAL syntax, including multiline lists, missing
        # semicolons on GROUP lines and numbered coefficients starting at 1.
        with open_tiff(cls.embedded) as ds:
            raster_copy(ds,folder/"fields.tif",driver="GTiff",RPB="YES",RPCTXT="YES")
        cls.rpb = (folder/"fields.RPB").read_text()
        cls.txt = (folder/"fields_RPC.TXT").read_text()
        cls.fields = json.loads(cls.text)
        cls.xml = "<RPC>"+"".join(f"<{k}>{v}</{k}>" for k,v in cls.fields.items())+"</RPC>"

    def assert_invalid(self, *sources):
        for source in sources:
            with self.subTest(source=str(source)[:80]), self.assertRaises(ValueError):
                parse(source)

    def test_reference_files_match_embedded_and_json(self):
        examples = [(self.text,"json"), (self.rpb,"rpb"), (self.txt,"rpc_txt"), (self.xml,"xml")]
        with open_tiff(self.raw) as raw, open_tiff(self.embedded) as embedded, open_tiff(self.dem) as dem:
            reference = Model(embedded,dem)
            self.assertNotIn("supplied_sha256",reference.metadata)
            for text, origin in examples:
                with self.subTest(origin=origin):
                    m = Model(raw,dem,text)
                    self.assertEqual(m.metadata["origin"],origin)
                    self.assertEqual(m.metadata["rpc_sha256"],reference.metadata["rpc_sha256"])
                    self.assertEqual(m.metadata["supplied_sha256"],hashlib.sha256(text.encode()).hexdigest())
                    self.assertEqual(m.footprint,reference.footprint)
                    x,y,valid = m.source_pixels([[11.]],[[45.]])
                    self.assertTrue(valid[0,0])
                    self.assertEqual((x[0,0],y[0,0]),(67.5,63.5))
                    with self.assertRaisesRegex(ValueError,"داخلی"):
                        Model(embedded,dem,text)

    def test_rpb_groups_coefficients_and_identity(self):
        alternative = self.rpb.replace("BEGIN_GROUP","START_GROUP").replace("= IMAGE","= IMAGE;")
        self.assertEqual(parse(alternative.replace("\n","\r\n")),parse(self.rpb))
        self.assert_invalid(
            self.rpb.replace("RPC00B","RPC00A"), self.rpb+self.rpb,
            self.rpb.replace("BEGIN_GROUP","END_GROUP"), self.rpb.replace("END_GROUP","START_GROUP"),
            self.rpb.replace("IMAGE","ANOTHER"), self.rpb.replace("lineOffset","sampOffset"),
            self.rpb.replace("lineOffset", "lineOffset = 2; LINE_OFF"),
            self.rpb.replace("lineNumCoef = (","lineNumCoef = (1,"),
            self.rpb.replace("lineNumCoef = (","lineNumCoef = (NaN,"),
            self.rpb.replace("63.5","63.5 feet"), self.rpb+'file = "other";')

    def test_numbered_coefficients_and_units(self):
        with_units = []
        for line in reversed(self.txt.splitlines()):
            key, value = line.split(":")
            unit = ""
            if "COEFF" not in key:
                unit = (" pixels" if key.startswith(("LINE", "SAMP")) else
                        " degrees" if key.startswith(("LAT","LONG")) else " meters")
            with_units.append(key+" = "+value+unit)
        text = "\ufeff"+"\r\n".join(with_units)
        self.assertEqual(parse(text),parse(self.txt))
        self.assert_invalid(text.replace(" meters"," feet"), text.replace(" pixels"," m"),
                            text.replace(" degrees"," radians"), self.txt+"\nLINE_OFF: 1",
                            self.txt.replace("LINE_NUM_COEFF_20","LINE_NUM_COEFF_21"),
                            self.txt.replace("LINE_NUM_COEFF_20","LINE_NUM_COEFF_0"),
                            self.txt.replace("LINE_NUM_COEFF_20","LINE_NUM_COEFF_01"),
                            self.txt.replace("LINE_NUM_COEFF_20","LINE_NUM_COEFF_19"),
                            self.txt+"\nLINE_NUM_COEFF: "+"0 "*20)

    def test_standalone_xml_schemas(self):
        tags = "".join(f'<MDI key="{k}">{v}</MDI>' for k,v in self.fields.items())
        pam = '<Metadata domain="RPC">'+tags+'</Metadata>'
        items = "".join(f'<Item domain="RPC" name="{k}">{v}</Item>' for k,v in self.fields.items())
        rpb = '<RPB><SPECID>RPC00B</SPECID><IMAGE>'
        for key,value in self.fields.items():
            name = key.replace("_","").replace("OFF","OFFSET").replace("COEFF","COEF")
            item = f"<{name}>{value}</{name}>"
            rpb += f"<{name}List>{item}</{name}List>" if "COEF" in name else item
        rpb += '</IMAGE></RPB>'
        for xml in (pam, '<PAMDataset>'+pam+'</PAMDataset>', '<GDALMetadata>'+items+'</GDALMetadata>',
                    rpb, '<?xml version="1.0" encoding="UTF-8"?>'+self.xml):
            self.assertEqual(parse(xml),parse(self.xml))
        self.assert_invalid(pam.replace('domain="RPC"','domain="GEOLOCATION"'),
                            '<PAMDataset>'+pam+pam+'</PAMDataset>',
                            rpb.replace("RPC00B","RPC00A"), rpb.replace("<IMAGE>","<IMAGE/><IMAGE>"),
                            '<RPC>'+self.xml+'</RPC>',self.xml.replace("LAT_OFF","LINE_OFF"))

    def test_no_external_xml_or_files(self):
        with patch("socket.socket.connect",side_effect=AssertionError("network")), \
                patch("builtins.open",side_effect=AssertionError("filesystem")):
            self.assert_invalid(
                '<!DOCTYPE RPC SYSTEM "file:///invalid">'+self.xml,
                '<!DOCTYPE RPC [<!ENTITY e SYSTEM "https://example.invalid/data">]>'+self.xml,
                '<?xml-stylesheet href="file:///external"?>'+self.xml,
                self.xml.replace("<RPC>",'<RPC xmlns:x="http://www.w3.org/2001/XInclude"><x:include href="test"/>'),
                self.xml.replace("<RPC>",'<RPC><Model href="file:///invalid"/>'),
                self.xml.replace("63.5","&#54;3.5"),self.xml+"<RPC/>","<RPC>"*260+"</RPC>"*260,
                "https://example.invalid/rpc.txt", "C:/model.RPB", "/vsicurl/file.jp2")

    def test_size_numeric_and_schema_guards(self):
        boundary = self.text.ljust(LIMIT)
        self.assertEqual(parse(boundary),parse(self.text))
        self.assert_invalid(boundary+" ",None,10,{},self.text+"\0","["*5000+"]"*5000,
                            self.text.replace("{",'{"LINE_OFF": 1,',1),
                            self.text.replace("{",'{"SPECID":"RPC00A",',1),
                            self.text.replace("63.5","0x7"), self.text.replace("63.5","--1"),
                            self.text.replace("63.5","1e-8999"), self.text.replace("63.5","1e9999"),
                            json.dumps(dict(self.fields,LAT_OFF=True)),json.dumps(dict(self.fields,LAT_OFF="45 deg")),
                            json.dumps(dict(self.fields,LINE_NUM_COEFF=[0]*19)),
                            json.dumps(dict(self.fields,LINE_NUM_COEFF=[0]*19+[False])))

    def test_parsed_model_still_requires_valid_geometry(self):
        with open_tiff(self.raw) as raw, open_tiff(self.dem) as dem:
            with self.assertRaisesRegex(ValueError,BAD_GEOMETRY):
                Model(raw,dem,self.txt.replace("LINE_DEN_COEFF_1: 1","LINE_DEN_COEFF_1: 0"))
            with self.assertRaises(ValueError):
                Model(raw,dem,self.xml.replace("<LAT_OFF>45", "<LAT_OFF>95"))
