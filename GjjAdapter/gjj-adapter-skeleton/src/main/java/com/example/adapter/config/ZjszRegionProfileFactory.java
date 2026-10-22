package com.example.adapter.config;

import java.util.LinkedHashMap;
import java.util.Map;

/** 根据接口文档构造四笔 ZJSZ 交易共用的地区配置。 */
public final class ZjszRegionProfileFactory {
    private static final String[] TX_CODES = {
            "ZJSZ001", "ZJSZ002", "ZJSZ003", "ZJSZ004"
    };

    private ZjszRegionProfileFactory() {
    }

    public static RegionProfile create(
            String regionId,
            boolean encryptionEnabled,
            String peerPublicKey,
            String selfPrivateKey,
            String nodeNo,
            String downstreamAddress,
            Map<String, String> endpointPaths) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(regionId);
        profile.setEncryptionEnabled(encryptionEnabled);
        profile.setPeerPublicKey(peerPublicKey);
        profile.setSelfPrivateKey(selfPrivateKey);
        profile.setNodeNo(nodeNo);
        profile.setDownstreamAddress(downstreamAddress);
        profile.setCharset("UTF-8");

        for (String txCode : TX_CODES) {
            profile.putCryptoScheme(txCode, "ENVELOPE_SM2_SM4");
            if (endpointPaths != null && endpointPaths.containsKey(txCode)) {
                profile.putEndpointPath(txCode, endpointPaths.get(txCode));
            }
        }
        configureCrypto(profile);
        configureFormats(profile);
        profile.putConfiguredValue("transaction.successCode", "0000");
        profile.putConfiguredValue("transaction.failureCode", "9999");
        configureFieldMappings(profile);
        configureCodeTables(profile);
        return profile;
    }

    private static void configureCrypto(RegionProfile profile) {
        profile.putCryptoParameter("sessionKeyBits", "128");
        profile.putCryptoParameter("sessionKeyEncoding", "Base64");
        profile.putCryptoParameter("sm4Transformation", "SM4/ECB/PKCS5Padding");
        profile.putCryptoParameter("sm4CiphertextEncoding", "Base64");
        profile.putCryptoParameter("plaintextCharset", "UTF-8");
        profile.putCryptoParameter("sm2KeyEncoding", "HEX");
        profile.putCryptoParameter("sm2CiphertextEncoding", "HEX");
        profile.putCryptoParameter("sm2CiphertextLayout", "C1C2C3");
        profile.putCryptoParameter("responseDataKeyRule", "REUSE_REQUEST_SESSION_KEY");
        profile.putCryptoParameter("documentLibrary", "Bouncy Castle 1.58");
    }

    private static void configureFormats(RegionProfile profile) {
        profile.putFormatRule("FSRQ.source", "yyyyMMdd");
        profile.putFormatRule("FSRQ.target", "yyyyMMdd");
        profile.putFormatRule("FSSJ.source", "HHmmss");
        profile.putFormatRule("FSSJ.target", "HHmmss");
        profile.putFormatRule("JKFFR.source", "yyyyMMdd");
        profile.putFormatRule("JKFFR.target", "yyyyMMdd");
        profile.putFormatRule("ZJZZRQ.source", "yyyyMMdd");
        profile.putFormatRule("ZJZZRQ.target", "yyyyMMdd");
        profile.putFormatRule("amount.sourceUnit", "元");
        profile.putFormatRule("amount.targetUnit", "元");
        profile.putFormatRule("FSLSH", "5位节点号+yyMMdd+9位顺序号");
        profile.putFormatRule("YWSQBH", "02+中心编号前6位+yyyyMMdd+8位顺序号");
    }

    private static void configureFieldMappings(RegionProfile profile) {
        String[] outerRequest = {
                "ZXBH", "YHBH", "FSLSH", "FSRQ", "FSSJ", "JYDM", "LSMY"
        };
        String[] commonResponse = {"ZXBH", "YHBH", "FSLSH", "JYDM", "JYJG", "JGMS"};
        String[] responseHeader = {"ZXBH", "YHBH", "FSLSH", "JYDM"};

        putIdentity(profile, "ZJSZ001.request.outer", outerRequest);
        putIdentity(profile, "ZJSZ001.request.data", fields001());
        putIdentity(profile, "ZJSZ001.request.downstream", concat(
                new String[]{"ZXBH", "YHBH", "FSLSH", "FSRQ", "FSSJ", "JYDM"}, fields001()));
        putIdentity(profile, "ZJSZ001.response.header", responseHeader);
        putIdentity(profile, "ZJSZ001.response.downstream", "JYJG", "JGMS", "KCHJE");
        putIdentity(profile, "ZJSZ001.response.outer", concat(commonResponse, new String[]{"DATA"}));
        putIdentity(profile, "ZJSZ001.response.data", "KCHJE");

        putIdentity(profile, "ZJSZ002.request.outer", outerRequest);
        putIdentity(profile, "ZJSZ002.request.data", fields002());
        putIdentity(profile, "ZJSZ002.request.downstream", concat(
                new String[]{"ZXBH", "YHBH", "FSLSH", "FSRQ", "FSSJ", "JYDM"}, fields002()));
        putIdentity(profile, "ZJSZ002.response.header", responseHeader);
        putIdentity(profile, "ZJSZ002.response.downstream", "JYJG", "JGMS");
        putIdentity(profile, "ZJSZ002.response.outer", commonResponse);

        putIdentity(profile, "ZJSZ003.request.outer", outerRequest);
        putIdentity(profile, "ZJSZ003.request.data", fields003());
        putIdentity(profile, "ZJSZ003.request.downstream", concat(
                new String[]{"ZXBH", "YHBH", "FSLSH", "FSRQ", "FSSJ", "JYDM"}, fields003()));
        putIdentity(profile, "ZJSZ003.response.header", responseHeader);
        putIdentity(profile, "ZJSZ003.response.downstream", "JYJG", "JGMS");
        putIdentity(profile, "ZJSZ003.response.outer", commonResponse);

        putIdentity(profile, "ZJSZ004.request.outer", outerRequest);
        putIdentity(profile, "ZJSZ004.request.data", fields004());
        putIdentity(profile, "ZJSZ004.request.downstream", concat(
                new String[]{"ZXBH", "YHBH", "FSLSH", "FSRQ", "FSSJ", "JYDM"}, fields004()));
        putIdentity(profile, "ZJSZ004.response.header", responseHeader);
        putIdentity(profile, "ZJSZ004.response.downstream", "JYJG", "JGMS");
        putIdentity(profile, "ZJSZ004.response.outer", commonResponse);
    }

    private static String[] fields001() {
        return new String[]{
                "XingMing", "ZJLX", "ZJHM", "JKRXM", "JKRZJLX", "JKRZJHM",
                "YZJKRGX", "SYDKWYBH", "FWZL", "FWZJ", "JKFFE", "JKFFR",
                "DKYE", "DKZT", "DKD", "DKLX"
        };
    }

    private static String[] fields002() {
        return new String[]{
                "YWSQBH", "XingMing", "ZJLX", "ZJHM", "JKRXM", "JKRZJLX",
                "JKRZJHM", "YZJKRGX", "SYDKWYBH", "FWZL", "FWZJ", "JKFFE",
                "JKFFR", "DKYE", "DKZT", "SQRSJ", "FWJZMJ", "DKD", "CHZE",
                "CHBJ", "CHLX", "HKLX", "YHSKZHMC", "YHSKZHHM", "SKYHMC",
                "SKYHLHH", "SLQD", "SQXY", "SFZMWJ", "GXZMWJ", "DKLX"
        };
    }

    private static String[] fields003() {
        return new String[]{
                "YWSQBH", "XingMing", "ZJLX", "ZJHM", "SYDKWYBH", "CHZE",
                "YWSHJG", "SHSBYY", "ZJZZZT", "ZZSBYY", "ZJZZRQ", "YHZJSLH"
        };
    }

    private static String[] fields004() {
        return new String[]{
                "YWSQBH", "XingMing", "ZJLX", "ZJHM", "SYDKWYBH", "CHZE",
                "CHJG", "CHSBYY", "CHSBZJLSH"
        };
    }

    private static void configureCodeTables(RegionProfile profile) {
        addIdentityTable(profile, "certificateType", new String[][]{
                {"01", "身份证"}, {"02", "军官证"}, {"03", "护照"},
                {"04", "外国人永久居留证"}, {"05", "港澳居民来往内地通行证（香港）"},
                {"06", "港澳居民来往内地通行证（澳门）"}, {"07", "台湾居民往来大陆通行证"},
                {"08", "边民出入境通行证"}, {"09", "临时居民身份证"}, {"10", "户口本"},
                {"11", "士兵证"}, {"12", "警官证"}, {"13", "外交人员证件"},
                {"14", "机动车驾驶证"}, {"15", "港澳台居民居住证(香港)"},
                {"16", "港澳台居民居住证(澳门)"}, {"17", "台湾居民居住证"},
                {"18", "统一社会信用代码"}, {"99", "其他"}
        });
        addIdentityTable(profile, "bank", new String[][]{
                {"102000", "中国工商银行"}, {"103000", "中国农业银行"},
                {"104000", "中国银行"}, {"105000", "中国建设银行"},
                {"301000", "交通银行"}, {"302000", "中信实业银行"},
                {"303000", "光大银行"}, {"304000", "华夏银行"},
                {"305000", "民生银行"}, {"306000", "广发银行"},
                {"307000", "平安银行"}, {"308000", "招商银行"},
                {"309000", "兴业银行"}, {"310000", "上海浦东发展银行"},
                {"313001", "宁波银行"}, {"313008", "江苏银行"},
                {"313009", "邮储银行"}, {"313041", "浙商银行"},
                {"313042", "金华银行"}, {"313049", "北京银行"},
                {"313051", "浙江农信社"}, {"313058", "温州银行"},
                {"313062", "杭州银行"}, {"313066", "渤海银行"},
                {"313074", "南京银行"}, {"313091", "绍兴银行"},
                {"313095", "嘉兴银行"}, {"313151", "湖州银行"},
                {"313152", "上海银行"}, {"313171", "浙江稠州商业银行"},
                {"313172", "杭州联合银行"}
        });
        addCenters(profile);
        addIdentityTable(profile, "administrativeDivision", new String[][]{
                {"330000", "浙江省"}, {"330100", "杭州市"}, {"330200", "宁波市"},
                {"330300", "温州市"}, {"330400", "嘉兴市"}, {"330500", "湖州市"},
                {"330600", "绍兴市"}, {"330700", "金华市"}, {"330800", "衢州市"},
                {"330900", "舟山市"}, {"331000", "台州市"}, {"331100", "丽水市"},
                {"330782", "义乌市"}, {"310000", "上海市"}, {"320000", "江苏省"},
                {"340000", "安徽省"}, {"000000", "其他"}
        });
        addIdentityTable(profile, "borrowerRelationship", new String[][]{
                {"01", "配偶"}, {"02", "父母（包括公婆、岳父母）"}, {"03", "子女及配偶"}
        });
        addIdentityTable(profile, "loanStatus", new String[][]{
                {"01", "正常"}, {"02", "逾期"}, {"03", "结清"}, {"04", "核销"}
        });
        addIdentityTable(profile, "loanType", new String[][]{{"01", "70年产权住宅商业贷款"}});
        addIdentityTable(profile, "repaymentType", new String[][]{
                {"01", "部分提前还款"}, {"02", "提前结清还款"}
        });
        addIdentityTable(profile, "acceptanceChannel", new String[][]{
                {"01", "银行APP"}, {"02", "银行柜面"}
        });
        addIdentityTable(profile, "auditResult", new String[][]{{"0", "审核成功"}, {"1", "审核失败"}});
        addIdentityTable(profile, "transferStatus", new String[][]{
                {"0", "成功"}, {"1", "处理中"}, {"9", "失败"}
        });
        addIdentityTable(profile, "repaymentResult", new String[][]{{"0", "成功"}, {"1", "失败"}});
        addIdentityTable(profile, "transactionResult", new String[][]{
                {"0000", "交易成功"}, {"9999", "交易失败"}
        });
    }

    private static void addCenters(RegionProfile profile) {
        String[][] centers = {
                {"000000000000000", "住房和城乡建设部", "C00000"},
                {"330000000000000", "浙江省住房和城乡建设厅", "C33000"},
                {"330101000000000", "浙江省直单位住房公积金管理中心", "C33011"},
                {"330100000000000", "杭州住房公积金管理中心", "C33010"},
                {"330200000000000", "宁波市住房公积金管理中心", "C33020"},
                {"330201000000000", "宁波市住房公积金管理中心余姚分中心", "C33021"},
                {"330202000000000", "宁波市住房公积金管理中心慈溪分中心", "C33022"},
                {"330203000000000", "宁波市住房公积金管理中心奉化分中心", "C33023"},
                {"330204000000000", "宁波市住房公积金管理中心宁海分中心", "C33024"},
                {"330205000000000", "宁波市住房公积金管理中心象山分中心", "C33025"},
                {"330206000000000", "宁波市住房公积金管理中心鄞州分中心", "C33026"},
                {"330207000000000", "宁波市住房公积金管理中心镇海分中心", "C33027"},
                {"330208000000000", "宁波市住房公积金管理中心北仑分中心", "C33028"},
                {"330300000000000", "温州市住房公积金管理中心", "C33030"},
                {"330301000000000", "温州市住房公积金管理中心瑞安分中心", "C33031"},
                {"330302000000000", "温州市住房公积金管理中心乐清分中心", "C33032"},
                {"330303000000000", "温州市住房公积金管理中心永嘉分中心", "C33033"},
                {"330304000000000", "温州市住房公积金管理中心平阳分中心", "C33034"},
                {"330305000000000", "温州市住房公积金管理中心苍南分中心", "C33035"},
                {"330306000000000", "温州市住房公积金管理中心文成分中心", "C33036"},
                {"330307000000000", "温州市住房公积金管理中心泰顺分中心", "C33037"},
                {"330308000000000", "温州市住房公积金管理中心洞头分中心", "C33038"},
                {"330400000000000", "嘉兴市住房公积金管理中心", "C33040"},
                {"330401000000000", "嘉兴市住房公积金管理中心嘉善分中心", "C33041"},
                {"330402000000000", "嘉兴市住房公积金管理中心平湖分中心", "C33042"},
                {"330403000000000", "嘉兴市住房公积金管理中心海盐分中心", "C33043"},
                {"330404000000000", "嘉兴市住房公积金管理中心海宁分中心", "C33044"},
                {"330405000000000", "嘉兴市住房公积金管理中心桐乡分中心", "C33045"},
                {"330500000000000", "湖州市住房公积金管理中心", "C33050"},
                {"330501000000000", "湖州市住房公积金管理中心德清分中心", "C33051"},
                {"330502000000000", "湖州市住房公积金管理中心长兴分中心", "C33052"},
                {"330503000000000", "湖州市住房公积金管理中心安吉分中心", "C33053"},
                {"330600000000000", "绍兴市住房公积金管理中心", "C33060"},
                {"330601000000000", "绍兴市住房公积金管理中心柯桥分中心", "C33061"},
                {"330602000000000", "绍兴市住房公积金管理中心上虞分中心", "C33062"},
                {"330603000000000", "绍兴市住房公积金管理中心诸暨分中心", "C33063"},
                {"330604000000000", "绍兴市住房公积金管理中心嵊州分中心", "C33064"},
                {"330605000000000", "绍兴市住房公积金管理中心新昌分中心", "C33065"},
                {"330700000000000", "金华市住房公积金管理中心", "C33070"},
                {"330701000000000", "金华市住房公积金管理中心婺城管理部", "C33071"},
                {"330702000000000", "金华市住房公积金管理中心金东管理部", "C33072"},
                {"330703000000000", "金华市住房公积金管理中心兰溪分中心", "C33073"},
                {"330704000000000", "金华市住房公积金管理中心东阳分中心", "C33074"},
                {"330705000000000", "金华市住房公积金管理中心永康分中心", "C33075"},
                {"330706000000000", "金华市住房公积金管理中心浦江分中心", "C33076"},
                {"330707000000000", "金华市住房公积金管理中心武义分中心", "C33077"},
                {"330708000000000", "金华市住房公积金管理中心磐安分中心", "C33078"},
                {"330800000000000", "衢州市住房公积金管理中心", "C33080"},
                {"330801000000000", "衢州市住房公积金管理中心衢化管理部", "C33081"},
                {"330802000000000", "衢州市住房公积金管理中心柯城分中心", "C33082"},
                {"330803000000000", "衢州市住房公积金管理中心衢江分中心", "C33083"},
                {"330804000000000", "衢州市住房公积金管理中心龙游分中心", "C33084"},
                {"330805000000000", "衢州市住房公积金管理中心江山分中心", "C33085"},
                {"330806000000000", "衢州市住房公积金管理中心常山分中心", "C33086"},
                {"330807000000000", "衢州市住房公积金管理中心开化分中心", "C33087"},
                {"330900000000000", "舟山市住房公积金管理中心", "C33090"},
                {"330901000000000", "舟山市住房公积金管理中心定海分中心", "C33091"},
                {"330902000000000", "舟山市住房公积金管理中心普陀分中心", "C33092"},
                {"330903000000000", "舟山市住房公积金管理中心岱山分中心", "C33093"},
                {"330904000000000", "舟山市住房公积金管理中心嵊泗分中心", "C33094"},
                {"331000000000000", "台州市住房公积金管理中心", "C33100"},
                {"331001000000000", "台州市住房公积金管理中心椒江分中心", "C33101"},
                {"331002000000000", "台州市住房公积金管理中心黄岩分中心", "C33102"},
                {"331003000000000", "台州市住房公积金管理中心路桥分中心", "C33103"},
                {"331004000000000", "台州市住房公积金管理中心临海分中心", "C33104"},
                {"331005000000000", "台州市住房公积金管理中心温岭分中心", "C33105"},
                {"331006000000000", "台州市住房公积金管理中心玉环分中心", "C33106"},
                {"331007000000000", "台州市住房公积金管理中心三门分中心", "C33107"},
                {"331008000000000", "台州市住房公积金管理中心仙居分中心", "C33108"},
                {"331009000000000", "台州市住房公积金管理中心天台分中心", "C33109"},
                {"331100000000000", "丽水市住房公积金管理中心", "C33110"},
                {"331100100000000", "丽水市住房公积金管理中心龙泉分中心", "C33111"},
                {"331100200000000", "丽水市住房公积金管理中心青田分中心", "C33112"},
                {"331100300000000", "丽水市住房公积金管理中心云和分中心", "C33113"},
                {"331100400000000", "丽水市住房公积金管理中心庆元分中心", "C33114"},
                {"331100500000000", "丽水市住房公积金管理中心缙云分中心", "C33115"},
                {"331100600000000", "丽水市住房公积金管理中心遂昌分中心", "C33116"},
                {"331100700000000", "丽水市住房公积金管理中心松阳分中心", "C33117"},
                {"331100800000000", "丽水市住房公积金管理中心景宁分中心", "C33118"},
                {"331200000000000", "义乌市住房公积金管理中心", "C33120"}
        };
        for (String[] center : centers) {
            profile.putIdentityCode("fundCenter", center[0], center[1]);
            profile.putCodeMapping("centerNode", center[0], center[2], center[1]);
        }
    }

    private static void putIdentity(RegionProfile profile, String name, String... fields) {
        Map<String, String> mappings = new LinkedHashMap<>();
        for (String field : fields) {
            mappings.put(field, field);
        }
        profile.putFieldMappings(name, mappings);
    }

    private static void addIdentityTable(RegionProfile profile, String dimension, String[][] values) {
        for (String[] value : values) {
            profile.putIdentityCode(dimension, value[0], value[1]);
        }
    }

    private static String[] concat(String[] first, String[] second) {
        String[] result = new String[first.length + second.length];
        System.arraycopy(first, 0, result, 0, first.length);
        System.arraycopy(second, 0, result, first.length, second.length);
        return result;
    }
}
