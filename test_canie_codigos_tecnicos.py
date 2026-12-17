import unittest

import pandas as pd

from canie_codigos_tecnicos import analisar_codigos, aplicar_codigos, ler_codigo, consolidar_grupos_confirmados


class CodigosTecnicosTest(unittest.TestCase):
    def registro(self, i, nome, lat=-20, ph=None, municipio="municipio"):
        return dict(
            id_linha=i, canie_txt=str(i), canie_principal="", id_linha_principal=float("nan"),
            grupo_duplicidade_auto="", status_tratamento="unico", motivo_tratamento="",
            nome_original_preservado=nome, uf_txt="mg", municipio_txt=municipio,
            latitude_num=lat, longitude_num=-44, ph=ph, nivel_validacao_num=2,
            tem_coordenada_valida=True, data_cadastro_dt=pd.Timestamp("2024-01-01"),
            tamanho_nome=len(nome),
        )

    def test_mesmo_codigo_preserva_ph(self):
        df=pd.DataFrame([
            self.registro(1,"Caverna AB-006"),
            self.registro(2,"AB_0006",lat=-20.0006,ph=13),
        ])
        audit=analisar_codigos(df,{"ph":"ph"})
        self.assertEqual(audit.decisao.tolist(),["duplicidade_automatica"])
        self.assertEqual(audit.id_principal.tolist(),[2])
        result=aplicar_codigos(df,audit)
        self.assertEqual(result.canie_principal.tolist(),["2","2"])
        self.assertEqual(result.status_tratamento.tolist(),["duplicado_remover","principal"])
        self.assertEqual(result.ph.iloc[1],13)

    def test_prefixos_incluindo_digitos_e_sufixos(self):
        self.assertEqual(ler_codigo("S11D_113")[0],ler_codigo("S11D-0113")[0])
        self.assertEqual(ler_codigo("S2-SF-078")[0],ler_codigo("S2SF_0078")[0])
        self.assertNotEqual(ler_codigo("AB-03A")[0],ler_codigo("AB-03B")[0])
        self.assertIsNone(ler_codigo("Lobo 1")[0])
        self.assertIsNone(ler_codigo("Gruta I 17")[0])

    def test_alias_so_pode_fundir_apos_confirmacao(self):
        df=pd.DataFrame([
            self.registro(1,"Caverna AB 05 (Caverna XY 140)"),
            self.registro(2,"Caverna CD 05 (Abrigo XY 140)"),
        ])
        auto=analisar_codigos(df,{})
        self.assertEqual(auto.decisao.tolist(),["revisar_manual"])
        self.assertIn("codigos_principais_diferentes",auto.motivo.iloc[0])
        assert_manual=analisar_codigos(df,{},confirmados=[("1","2")])
        self.assertEqual(assert_manual.decisao.tolist(),["confirmado_manual"])
        blocked=analisar_codigos(df,{},confirmados=[("1","2")],vetados=[("1","2")])
        self.assertEqual(blocked.decisao.tolist(),["revisar_manual"])

    def test_conflito_de_ph_e_terceiro_registro(self):
        df=pd.DataFrame([
            self.registro(1,"AB-006",ph=13),self.registro(2,"AB_0006",ph=17),
        ])
        audit=analisar_codigos(df,{"ph":"ph"})
        self.assertEqual(audit.motivo.tolist(),["medidas_divergentes"])
        third=pd.DataFrame([self.registro(3,"Caverna AB 6")])
        audit=analisar_codigos(pd.concat([df,third],ignore_index=True),{})
        self.assertEqual(audit.decisao.tolist(),["revisar_manual"]*3)
        self.assertTrue(audit.motivo.str.contains("terceiro_registro").all())

    def test_exclui_geometrias_invalidas_municipios_e_raios_diferentes(self):
        df=pd.DataFrame([
            self.registro(1,"AB-006"), self.registro(2,"AB_0006",lat=-20.002),
            self.registro(3,"AB 6",municipio="outro"),
            self.registro(4,"AB-006",lat=float("nan")),
        ])
        self.assertTrue(analisar_codigos(df,{}).empty)

    def test_redireciona_registro_eliminado_no_fluxo_anterior(self):
        member=self.registro(3,"XY 01")
        member.update(status_tratamento="duplicado_remover",canie_principal="1",id_linha_principal=1)
        df=pd.DataFrame([
            self.registro(1,"AB-006"),self.registro(2,"AB_0006",ph=17),member
        ])
        audit=analisar_codigos(df,{"ph":"ph"})
        final=aplicar_codigos(df,audit)
        self.assertEqual(final.canie_principal.tolist(),["2","2","2"])
        self.assertEqual(final.status_tratamento.iloc[2],"duplicado_remover")


    def test_grupo_confirmado_preserva_ph_alternativa(self):
        df = pd.DataFrame([
            self.registro(1, "AB 1", ph=21),
            self.registro(2, "CD 2", ph=20),
            self.registro(3, "EF 3"),
        ])
        confirmados = pd.DataFrame({
            "canie_membro": ["1", "2", "3"],
            "canie_principal": ["2", "2", "2"],
            "justificativa": ["Critério de procedência.", "", ""],
        })
        result, audit = consolidar_grupos_confirmados(df, confirmados, {"ph": "ph"})
        self.assertEqual(result.canie_principal.tolist(), ["2", "2", "2"])
        self.assertEqual(result.loc[result.status_tratamento.eq("principal"), "ph"].tolist(), [20])
        self.assertEqual(audit.loc[audit.canie_membro.eq("1"), "ph_original"].tolist(), [21])
        with self.assertRaises(ValueError):
            consolidar_grupos_confirmados(df, confirmados.assign(justificativa=""), {"ph": "ph"})
        with self.assertRaises(ValueError):
            consolidar_grupos_confirmados(df, confirmados, {"ph": "ph"}, vetados=[("1", "3")])


if __name__ == "__main__":
    unittest.main()
