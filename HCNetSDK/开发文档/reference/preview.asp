<!doctype html>
<html>
<head>
	<title></title>
	<meta http-equiv="Content-Type" content="text/html; charset=utf-8" />
	<meta http-equiv="X-UA-Compatible" content="IE=edge" >
	<meta http-equiv="Pragma" content="no-cache" />
	<meta http-equiv="Cache-Control" content="no-cache, must-revalidate" />
	<meta http-equiv="Expires" content="0" />
	<meta name="format-detection" content="telephone=no">
	<script>
		document.write("<link type='text/css' href='../ui/css/ui.css?version=" + new Date().getTime() + "' rel='stylesheet' />");
	</script>
</head>
<body class="preview min-width1280">
<div class="layout-north" id="header" ng-controller="headerController">
	<div class="header" ng-include="'common/header.asp'" onload="headerLoaded()"></div>
</div>
<div class="layout-west" id="channel" ng-controller="channelController">
	<div class="channel" ng-include="'common/channel.asp'" onload="channelLoaded()"></div>
</div>
<div class="layout-center">
	<div class="layout-center-inner" id="plugin" ng-controller="pluginController">
		<div class="plugin preview-plugin" ng-include="'common/plugin.asp'" onload="pluginLoaded()"></div>
	</div>
	<div class="layout-south-inner" id="tool" ng-controller="toolController">
	    <div class="ng-hide" ng-if="bSupportPanomicMap" ng-show="bExpendPanoramicMap"><iframe id="panoramicMap" class="panoramic-iframe" ng-src="panorama/panorama.asp"></iframe></div>
		<div class="tool" ng-include="'common/tool.asp'"  onload="toolLoaded()"></div>
	</div>
</div>
<div class="layout-east">
	<div id="panelTabs" class="tabs panel-tabs">
	    <ul id="panel" class="panel" ng-controller="panelController">
			<li module="ptzConfig">
				<a id="ptzConfig" href="sidePanel/ptzConfig.asp" hidefocus title="{{oLan.ptz}}">
					<div class="height17"><i class="nav-btn ptzConfig"></i></div>
					<span class="ellipsis" ng-bind="oLan.ptz"></span>
				</a>
			</li>
			<li module="generalConfig" ng-show="!oCap.bForceNotShow && oCap.bWndPlay">
				<a href="sidePanel/generalConfig.asp" hidefocus title="{{oLan.generalParams}}">
					<div class="height17"><i class="nav-btn generalConfig"></i></div>
					<span class="ellipsis" ng-bind="oLan.generalParams"></span>
				</a>
			</li>
			<li module="vcaConfig" ng-show="!oCap.bForceNotShow && oCap.bSupportVCA && oCap.bWndPlay && !oCap.bSupportPTZ">
				<a href="sidePanel/vcaConfig.asp" hidefocus title="{{oLan.intelligentCfg}}">
					<div class="height17"><i class="nav-btn vcaConfig"></i></div>
					<span class="ellipsis" ng-bind="oLan.intelligentCfg"></span>
				</a>
			</li>
			<li ng-show="oCap.bForceNotShow || !oCap.bWndPlay"></li>
			<li ng-show="oCap.bForceNotShow || !oCap.bSupportVCA || !oCap.bWndPlay || oCap.bSupportPTZ"></li>
	    </ul>
	</div>
</div>
<div class="layout-south">
	<div class="footer" id="footer"></div>
</div>
</body>
<script id="seajsnode" src="../script/lib/seajs/seajs/sea.min.js"></script>
<script>
	document.write("<script src='../script/lib/seajs/config/sea-config.js?version=" + new Date().getTime() + "' ></scr" + "ipt>");
</script>
<script for=main_plugin_multiVideoActiveX event="GetSelectWndInfo(SelectWndInfo)">
	try {
		GetSelectWndInfo(SelectWndInfo);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="PluginEventHandler(iEventType, iParam1, iParam2)">
	try {
		PluginEventHandler(iEventType, iParam1, iParam2);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="ZoomInfoCallback(szZoomInfo)">
	try {
		ZoomInfoCallback(szZoomInfo);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="PTZCtrlCallback(iWndIndex, iMouseActionType, iPTZActionType)">
	try {
		PTZCtrlCallback(iWndIndex, iMouseActionType, iPTZActionType);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="MouseEvent(szXml)">
	try {
		MouseEvent(szXml);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="KeyBoardEvent(szXml)">
	try {
		KeyBoardEvent(szXml);
	} catch (e) {
		// todo something
	}
</script>
<script for=main_plugin_multiVideoActiveX event="GetFishPTZInfo(szPTZInfo)">
	try {
		GetFishPTZInfo(szPTZInfo);
	} catch (e) {
		// todo something
	}
</script>
</html>